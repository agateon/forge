#!/usr/bin/env python3
"""Continuous fresh-session autonomous loop driver for Forge (v0.5.9).

Reuses proto.py and forge_lib in-process (zero second controller):
- Pre-claim harness capability preflight (fails exit 2 BEFORE claiming any lease).
- Bounded same-role session reuse & strict evaluation boundary isolation.
- Cross-platform process-group timeout management (no external timeout/pkill needed).
- Unknown-timeout reconciliation without incrementing logic fail_count.
- Scoped staging via proto.cmd_driver_settle (never blind git add -A).
- Supports AUTO, driver-managed serial AGENT, legacy self-claiming AGENT, and parallel_worktree.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import proto  # noqa: E402
from forge_lib import auto_exec, config_policy, coordination, verify_signals  # noqa: E402

SUPPORTED_NATIVE_HARNESSES = ("codex", "claude", "opencode")
KNOWN_HARNESSES = ("codex", "claude", "opencode", "dsh", "custom")


def _has_origin(repo_root: Path) -> bool:
    proc = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _integration_branch(repo_root: Path) -> str:
    """Resolve concrete active integration branch via shared config_policy helper."""
    return config_policy.resolve_effective_integration_branch(repo_root)


def evaluate_cross_round_stall(
    prev_fingerprint: tuple[str, str, str, str, int] | None,
    curr_fingerprint: tuple[str, str, str, str, int],
    consecutive_stalls: int,
    max_stall_rounds: int = 3,
) -> tuple[bool, int, str]:
    """Return (should_stop, updated_stalls, reason_code) for cross-round no-progress detection."""
    if max_stall_rounds <= 0:
        return False, 0, "DISABLED"
    if prev_fingerprint == curr_fingerprint:
        updated = consecutive_stalls + 1
        if updated >= max_stall_rounds:
            return True, updated, "CROSS_ROUND_STALL_STOP"
        return False, updated, "STALL_COUNTING"
    return False, 0, "PROGRESS"


def _stall_state_path(repo_root: Path) -> Path:
    return repo_root / ".tmp" / "forge-loop-stall-state.json"


def _load_stall_state(repo_root: Path) -> tuple[tuple[str, str, str, str, int] | None, int]:
    path = _stall_state_path(repo_root)
    if not path.is_file():
        return None, 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None, 0
        raw_fp = data.get("prev_round_fingerprint")
        fp: tuple[str, str, str, str, int] | None = None
        if isinstance(raw_fp, list) and len(raw_fp) == 5:
            fp = (str(raw_fp[0]), str(raw_fp[1]), str(raw_fp[2]), str(raw_fp[3]), int(raw_fp[4]))
        stalls = max(0, int(data.get("consecutive_stalls", 0) or 0))
        return fp, stalls
    except (OSError, ValueError, TypeError):
        return None, 0


def _save_stall_state(
    repo_root: Path,
    fingerprint: tuple[str, str, str, str, int],
    consecutive_stalls: int,
) -> None:
    path = _stall_state_path(repo_root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "prev_round_fingerprint": list(fingerprint),
            "consecutive_stalls": int(consecutive_stalls),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _compute_progress_fingerprint(
    repo_root: Path,
    project_action: str,
    task_id: str,
    decision: str,
    pending_inputs_count: int,
) -> tuple[str, str, str, str, int]:
    """Compute stall fingerprint from effective product state rather than bare administrative HEAD."""
    try:
        from forge_lib import auto_exec as _ae
        progress_token = str(_ae.compute_product_tree_digest(repo_root) or "")
    except Exception:
        progress_token = _git_head_sha(repo_root)
    return (progress_token, project_action, task_id, decision, int(pending_inputs_count))


def _git_head_sha(repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _sync_integration(repo_root: Path) -> bool:
    branch = _integration_branch(repo_root)
    cur = subprocess.run(
        ["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    active = cur.stdout.strip() if cur.returncode == 0 else ""
    if active != branch:
        return True
    f = subprocess.run(
        ["git", "fetch", "--no-tags", "origin", f"refs/heads/{branch}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if f.returncode != 0:
        return False
    m = subprocess.run(
        ["git", "merge", "--ff-only", "FETCH_HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if m.returncode != 0:
        return False
    h1 = _git_head_sha(repo_root)
    fh = subprocess.run(
        ["git", "rev-parse", "FETCH_HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return bool(h1 and fh.returncode == 0 and h1 == fh.stdout.strip())


def _read_fencing_token(repo_root: Path) -> int:
    for rel in (".agents/coordination.json", ".agents/lock.json"):
        p = repo_root / rel
        if p.is_file():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                return int((d.get("fencing_token", 0) if isinstance(d, dict) else 0) or 0)
            except Exception:
                return 0
    return 0


def _state_lock_file(repo_root: Path) -> str:
    return ".agents/coordination.json" if (repo_root / ".agents/coordination.json").is_file() else ".agents/lock.json"


_STDOUT_LOCK = threading.Lock()


def _capture_json_call(fn: Any, *args: Any, **kwargs: Any) -> tuple[int, dict[str, Any], str]:
    buf = io.StringIO()
    with _STDOUT_LOCK, contextlib.redirect_stdout(buf):
        rc = fn(*args, **kwargs)
    raw = buf.getvalue().strip()
    data: dict[str, Any] = {}
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                data = parsed
        except Exception:
            pass
    return int(rc), data, raw


def preflight_harness(harness: str, harness_cmd: str, *, adapter: str = "") -> tuple[bool, str]:
    """Validate harness availability BEFORE claiming any lease (U6M7-C2)."""
    if adapter == "connector-3d":
        return False, "Adapter 'connector-3d' uses Connector transport (.agents/adapters/connector-3d.md), not Native Git forge-loop."
    h = str(harness or "").strip().lower()
    cmd = str(harness_cmd or "").strip()
    if h == "dsh" and not cmd:
        return (
            False,
            "DSH CLI flags vary by version; use DSH native automation or set FORGE_HARNESS_CMD before running forge-loop.",
        )
    if h == "custom" and not cmd:
        return False, "Harness 'custom' requires FORGE_HARNESS_CMD to be set."
    if h not in KNOWN_HARNESSES and not cmd:
        return False, f"Unknown harness '{harness}'. Set FORGE_HARNESS_CMD for custom runners."
    if h in SUPPORTED_NATIVE_HARNESSES and not cmd and shutil.which(h) is None:
        py_cmd = verify_signals.default_python_cmd()
        return False, (
            f"Harness CLI '{h}' not found in PATH. Install '{h}' (or another native CLI: {'/'.join(SUPPORTED_NATIVE_HARNESSES)}), "
            f"set FORGE_HARNESS_CMD, or use host-session Driver mode (`{py_cmd} .agents/scripts/proto.py driver-begin --owner <SLOT_ID> --json` + `driver-settle --json`)."
        )
    return True, ""


_RATE_LIMIT_TOKENS = ("rate limit", "rate_limit", "ratelimit", "too many requests", "http 429", "429 too many", "retry-after")
_QUOTA_TOKENS = ("quota exceeded", "insufficient_quota", "quota exhausted", "credit balance", "usage limit", "billing limit", "exceeded your current")
_BINARY_MISSING_TOKENS = ("command not found", "not found in path", "executable file not found")


def classify_failover_reason(
    rc: int,
    timed_out: bool,
    output_text: str,
    *,
    unavailable_binary: bool = False,
    timeout_count: int = 0,
    max_timeouts_before_failover: int = 2,
) -> str | None:
    """Classify whether a harness failure qualifies for multi-harness failover."""
    if unavailable_binary:
        return "unavailable_binary"
    low = (output_text or "").lower()
    if rc in (126, 127) and any(tok in low for tok in _BINARY_MISSING_TOKENS):
        return "unavailable_binary"
    if any(tok in low for tok in _RATE_LIMIT_TOKENS):
        return "rate_limit"
    if any(tok in low for tok in _QUOTA_TOKENS):
        return "quota_exhausted"
    if (timed_out or rc == 124) and timeout_count >= max(1, int(max_timeouts_before_failover)):
        return "repeated_timeout"
    return None


def _record_routing_audit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    role: str,
    selected_harness: str,
    attempted_harnesses: list[str],
    failover_triggered: bool,
    failover_reason: str,
    routing_mode: str = "single",
    epoch: int = 0,
    owner: str = "",
) -> Path | None:
    """Append a structured harness routing audit record to <goal_dir>/PROGRESS.jsonl."""
    try:
        gdir = proto._resolve_goal_dir(repo_root, goal_id=goal_id or None)
    except Exception:
        return None
    if not gdir.is_dir():
        return None
    prog_path = gdir / "PROGRESS.jsonl"
    record: dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "action": "harness_routing",
        "task_id": task_id,
        "node": owner,
        "epoch": int(epoch or 0),
        "routing_role": role,
        "routing_mode": routing_mode,
        "selected_harness": selected_harness,
        "attempted_harnesses": list(attempted_harnesses),
        "failover_triggered": bool(failover_triggered),
        "failover_reason": failover_reason or "",
    }
    with prog_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return prog_path


def run_with_harness_failover(
    repo_root: Path,
    *,
    role: str,
    candidates: list[dict[str, Any]],
    failover_on: list[str],
    max_timeouts_before_failover: int = 2,
    preflight_fn: Any = None,
    run_fn: Any,
    goal_id: str = "",
    task_id: str = "",
    epoch: int = 0,
    owner: str = "",
    record_audit: bool = True,
    routing_enabled: bool = False,
) -> tuple[int, bool, str, dict[str, Any]]:
    """Execute a harness candidate queue with automatic failover and PROGRESS.jsonl audit."""
    check_pre = preflight_fn or preflight_harness
    allowed = {str(x).strip().lower() for x in (failover_on or []) if str(x).strip()}
    attempted: list[str] = []
    failover_reasons: list[str] = []
    selected = candidates[0]["harness"] if candidates else ""
    last_rc, last_to, last_out = 1, False, ""
    max_to = max(1, int(max_timeouts_before_failover or 2))

    for idx, cand in enumerate(candidates):
        c_harness = str(cand.get("harness") or "").strip().lower()
        c_cmd = str(cand.get("cmd") or "").strip()
        c_adapter = str(cand.get("adapter") or "").strip()
        has_next = idx + 1 < len(candidates)

        ok_pre, pre_err = check_pre(c_harness, c_cmd, adapter=c_adapter)
        if not ok_pre:
            attempted.append(c_harness)
            reason = classify_failover_reason(127, False, pre_err, unavailable_binary=True) or "unavailable_binary"
            failover_reasons.append(reason)
            last_rc, last_to, last_out = 127, False, pre_err
            if has_next and reason in allowed:
                print(
                    f"[forge:loop] WARN: Harness '{c_harness}' unavailable ({reason}); failing over to '{candidates[idx + 1]['harness']}'.",
                    file=sys.stderr,
                )
                continue
            selected = c_harness
            break

        timeout_count = 0
        while True:
            attempted.append(c_harness)
            rc, timed_out, out = run_fn(cand)
            last_rc, last_to, last_out = int(rc), bool(timed_out), str(out or "")
            selected = c_harness
            if last_rc == 0:
                audit = {
                    "routing_role": role,
                    "routing_mode": "multi_harness" if (routing_enabled and len(candidates) > 1) else "single",
                    "selected_harness": selected,
                    "attempted_harnesses": attempted,
                    "failover_triggered": len(set(attempted)) > 1 or bool(failover_reasons),
                    "failover_reason": failover_reasons[-1] if failover_reasons else "",
                }
                if record_audit and (routing_enabled or audit["failover_triggered"]):
                    _record_routing_audit(
                        repo_root,
                        goal_id=goal_id,
                        task_id=task_id,
                        role=role,
                        selected_harness=selected,
                        attempted_harnesses=attempted,
                        failover_triggered=audit["failover_triggered"],
                        failover_reason=audit["failover_reason"],
                        routing_mode=audit["routing_mode"],
                        epoch=epoch,
                        owner=owner,
                    )
                return 0, False, last_out, audit

            if last_to or last_rc == 124:
                timeout_count += 1
                if timeout_count < max_to and "repeated_timeout" in allowed and has_next:
                    continue

            reason = classify_failover_reason(
                last_rc,
                last_to,
                last_out,
                timeout_count=timeout_count,
                max_timeouts_before_failover=max_to,
            )
            if reason and reason in allowed and has_next:
                failover_reasons.append(reason)
                print(
                    f"[forge:loop] WARN: Harness '{c_harness}' failed ({reason}, exit={last_rc}); failing over to '{candidates[idx + 1]['harness']}'.",
                    file=sys.stderr,
                )
                break
            audit = {
                "routing_role": role,
                "routing_mode": "multi_harness" if (routing_enabled and len(candidates) > 1) else "single",
                "selected_harness": selected,
                "attempted_harnesses": attempted,
                "failover_triggered": len(set(attempted)) > 1 or bool(failover_reasons),
                "failover_reason": reason or (failover_reasons[-1] if failover_reasons else ""),
            }
            if record_audit and (routing_enabled or audit["failover_triggered"]):
                _record_routing_audit(
                    repo_root,
                    goal_id=goal_id,
                    task_id=task_id,
                    role=role,
                    selected_harness=selected,
                    attempted_harnesses=attempted,
                    failover_triggered=audit["failover_triggered"],
                    failover_reason=audit["failover_reason"],
                    routing_mode=audit["routing_mode"],
                    epoch=epoch,
                    owner=owner,
                )
            return last_rc, last_to, last_out, audit

    audit = {
        "routing_role": role,
        "routing_mode": "multi_harness" if (routing_enabled and len(candidates) > 1) else "single",
        "selected_harness": selected,
        "attempted_harnesses": attempted,
        "failover_triggered": len(set(attempted)) > 1 or bool(failover_reasons),
        "failover_reason": failover_reasons[-1] if failover_reasons else "",
    }
    if record_audit and (routing_enabled or audit["failover_triggered"]):
        _record_routing_audit(
            repo_root,
            goal_id=goal_id,
            task_id=task_id,
            role=role,
            selected_harness=selected,
            attempted_harnesses=attempted,
            failover_triggered=audit["failover_triggered"],
            failover_reason=audit["failover_reason"],
            routing_mode=audit["routing_mode"],
            epoch=epoch,
            owner=owner,
        )
    return last_rc, last_to, last_out, audit



def _extract_native_session_id(harness: str, stdout_text: str) -> str | None:
    """Extract a native CLI session/thread ID from JSON or JSONL stdout (U6M8-C3)."""
    text = (stdout_text or "").strip()
    if not text:
        return None
    h = str(harness or "").strip().lower()

    def _from_obj(obj: Any) -> str | None:
        if not isinstance(obj, dict):
            return None
        if h == "codex":
            for key in ("thread_id", "session_id"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
            for nest in ("thread", "session"):
                sub = obj.get(nest)
                if isinstance(sub, dict):
                    for key in ("id", "thread_id", "session_id"):
                        val = sub.get(key)
                        if isinstance(val, str) and val.strip():
                            return val.strip()
        elif h == "claude":
            val = obj.get("session_id")
            if isinstance(val, str) and val.strip():
                return val.strip()
        elif h == "opencode":
            for key in ("sessionID", "session_id"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
            part = obj.get("part")
            if isinstance(part, dict):
                for key in ("sessionID", "session_id"):
                    val = part.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        else:
            for key in ("session_id", "thread_id", "sessionID"):
                val = obj.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        return None

    # Parse full JSON document first (e.g. claude --output-format json)
    try:
        full_obj = json.loads(text)
        found = _from_obj(full_obj)
        if found:
            return found
    except ValueError:
        pass

    # Fallback to JSONL event stream (e.g. codex --json, opencode --format json)
    last_found: str | None = None
    for line in text.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        found = _from_obj(obj)
        if found:
            last_found = found
    return last_found


def _build_harness_argv(
    harness: str,
    harness_cmd: str,
    prompt: str,
    *,
    session_reuse: bool = False,
    native_session_id: str | None = None,
) -> list[str] | str:
    if harness_cmd.strip():
        if verify_signals.is_windows():
            return harness_cmd
        return verify_signals.build_shell_argv(harness_cmd)
    h = harness.strip().lower()
    sid = str(native_session_id or "").strip() or None
    if h == "codex":
        if session_reuse and sid:
            return ["codex", "exec", "resume", sid, "--json", prompt]
        if session_reuse:
            return ["codex", "exec", "--json", prompt]
        return ["codex", "exec", prompt]
    if h == "claude":
        if session_reuse and sid:
            return ["claude", "-p", "--resume", sid, "--output-format", "json", prompt]
        if session_reuse:
            return ["claude", "-p", "--output-format", "json", prompt]
        return ["claude", "-p", prompt]
    if h == "opencode":
        if session_reuse and sid:
            return ["opencode", "run", "--session", sid, "--format", "json", prompt]
        if session_reuse:
            return ["opencode", "run", "--format", "json", prompt]
        return ["opencode", "run", prompt]
    raise ValueError(f"Cannot build argv for harness '{harness}' without FORGE_HARNESS_CMD")


def _terminate_process_group(proc: subprocess.Popen[Any], grace_secs: float = 5.0) -> None:
    verify_signals.terminate_process_tree(proc, grace_secs=grace_secs)


_MAX_CAPTURED_STDOUT_BYTES = 4 * 1024 * 1024


def _run_harness_subprocess(
    argv: list[str] | str,
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_secs: int,
    active_procs: set[subprocess.Popen[Any]] | None = None,
    procs_lock: threading.Lock | None = None,
    stop_event: threading.Event | None = None,
    capture_stdout: bool = False,
    merge_stderr: bool = False,
) -> tuple[int, bool, str]:
    """Run harness in its own process group with cross-platform timeout and stop_event handling."""
    # contract: V518-C2
    eff_win = verify_signals.is_windows()
    child_env = dict(env)
    child_env.setdefault("PYTHONIOENCODING", "utf-8")
    popen_kwargs: dict[str, Any] = {
        "cwd": cwd,
        "env": child_env,
        "stdout": subprocess.PIPE if capture_stdout else None,
        "stderr": subprocess.STDOUT if (capture_stdout and merge_stderr) else None,
        "text": True if capture_stdout else False,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if eff_win:
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        if isinstance(argv, str):
            popen_kwargs["shell"] = True
    else:
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(argv, **popen_kwargs)
    captured_chunks: list[str] = []
    captured_bytes = 0
    reader_thread: threading.Thread | None = None

    def _drain_stdout() -> None:
        nonlocal captured_bytes
        if proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                try:
                    sys.stdout.write(line)
                    sys.stdout.flush()
                except Exception:
                    pass
                b_len = len(line.encode("utf-8", errors="ignore"))
                if captured_bytes + b_len <= _MAX_CAPTURED_STDOUT_BYTES:
                    captured_chunks.append(line)
                    captured_bytes += b_len
        except Exception:
            pass
        finally:
            try:
                proc.stdout.close()
            except Exception:
                pass

    if capture_stdout:
        reader_thread = threading.Thread(target=_drain_stdout, daemon=True)
        reader_thread.start()

    if active_procs is not None and procs_lock is not None:
        with procs_lock:
            active_procs.add(proc)
    timed_out = False
    deadline = (time.monotonic() + timeout_secs) if (timeout_secs and timeout_secs > 0) else None
    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                _terminate_process_group(proc, grace_secs=2.0)
                rc = 130
                break
            wait_step = 0.2
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    _terminate_process_group(proc, grace_secs=5.0)
                    rc = 124
                    break
                wait_step = min(wait_step, remaining)
            try:
                rc = proc.wait(timeout=wait_step)
                break
            except subprocess.TimeoutExpired:
                continue
    finally:
        if reader_thread is not None:
            reader_thread.join(timeout=2.0)
        if active_procs is not None and procs_lock is not None:
            with procs_lock:
                active_procs.discard(proc)
    return int(rc), timed_out, ("".join(captured_chunks) if capture_stdout else "")


def _driver_release_lock(repo_root: Path, *, goal_id: str | None = None, push: bool = True) -> None:
    try:
        gdir = proto._resolve_goal_dir(repo_root, goal_id=goal_id)
    except Exception:
        gdir = None
    if gdir is not None:
        for fname in ("TASKS.yaml", "PROGRESS.jsonl", "HANDOFF.md", "RELEASE.json"):
            fpath = gdir / fname
            rel = str(fpath.relative_to(repo_root))
            subprocess.run(["git", "checkout", "--", rel], cwd=repo_root, capture_output=True, check=False)
    tmp_dir = repo_root / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    unlock_msg = tmp_dir / "driver-failure-unlock-msg.txt"
    with _STDOUT_LOCK, contextlib.redirect_stdout(io.StringIO()):
        proto.cmd_unlock(repo_root, write_commit_msg=unlock_msg)
    state_rel = _state_lock_file(repo_root)
    subprocess.run(["git", "add", "--", state_rel], cwd=repo_root, capture_output=True, check=False)
    if unlock_msg.is_file():
        subprocess.run(
            ["git", "commit", "--only", "-F", str(unlock_msg), "--", state_rel],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
    if push and _has_origin(repo_root):
        branch = _integration_branch(repo_root)
        subprocess.run(
            ["git", "push", "origin", f"HEAD:refs/heads/{branch}"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )


def _compute_session_env(
    active_session: dict[str, str] | None,
    *,
    session_policy: dict[str, Any],
    goal_id: str,
    mode: str,
    owner: str,
    epoch: int,
) -> tuple[dict[str, str] | None, dict[str, str], str]:
    """Enforce bounded same-role session reuse and evaluation boundary isolation (U6M7-C2)."""
    mode_up = str(mode or "").strip().upper()
    reuse_allowed = bool(session_policy.get("session_reuse_allowed", False))
    requires_fresh = bool(session_policy.get("requires_fresh_independent_session", False))
    same_role_mode = mode_up in {"IMPLEMENT", "REWORK"}

    if requires_fresh or not same_role_mode or not reuse_allowed:
        eff_owner = owner
        if requires_fresh and not ("-eval-" in owner or "-rev-" in owner):
            eff_owner = f"{owner}-eval-e{epoch}"
        session_key = f"forge-eval-{goal_id or 'goal'}-{mode_up.lower()}-e{epoch}"
        return (
            None,
            {
                "FORGE_SESSION_KEY": session_key,
                "FORGE_SESSION_REUSE": "0",
            },
            eff_owner,
        )

    if active_session and active_session.get("goal_id") == goal_id and active_session.get("key"):
        return (
            active_session,
            {
                "FORGE_SESSION_KEY": active_session["key"],
                "FORGE_SESSION_REUSE": "1",
            },
            owner,
        )

    new_key = f"forge-impl-{goal_id or 'goal'}-{owner}-e{epoch}"
    new_session = {"goal_id": goal_id, "key": new_key}
    return (
        new_session,
        {
            "FORGE_SESSION_KEY": new_key,
            "FORGE_SESSION_REUSE": "1",
        },
        owner,
    )


def _build_parallel_prompt(
    wt: Path,
    gid: str,
    tid: str,
    uk: str,
    mode: str,
    scope_csv: str,
    owner: str,
    epoch: int,
    branch: str,
    result_file: Path,
    contract_file: Path,
) -> tuple[str, str]:
    gdir = proto._resolve_goal_dir(wt, goal_id=gid or None)
    tpath = gdir / "TASKS.yaml"
    tdoc = proto.parse_tasks_yaml(tpath.read_text(encoding="utf-8")) if tpath.is_file() else {"tasks": []}
    tobj = next((t for t in tdoc.get("tasks", []) if str(t.get("id", "")) == tid), {}) or {}
    write_scope = [str(x).strip() for x in (tobj.get("write_scope") or []) if str(x).strip()]
    if not write_scope and scope_csv:
        write_scope = [x.strip() for x in scope_csv.split(",") if x.strip()]
    verify_cmd = str(tobj.get("verify_cmd") or "").strip()
    bdd = [str(x).strip() for x in (tobj.get("bdd_criteria") or []) if str(x).strip()]
    task_title = str(tobj.get("title") or "").strip()
    fail_count = int(tobj.get("fail_count", 0) or 0)
    review_rounds = int(tobj.get("review_rounds", 0) or 0)
    auth_refs = proto._extract_goal_authority_refs(wt)
    goal_title, anti_goals = proto._extract_goal_context(wt, goal_id=gid or None)

    ec = auto_exec.build_execution_contract(
        action="DISPATCH",
        project_action="EXECUTE_SLICE",
        execution_mode="AGENT",
        mode=mode,
        task_id=tid,
        goal_id=gid,
        fencing_token=epoch,
        next_epoch=epoch,
        branch=branch,
        worker_owner=owner,
        write_scope=write_scope,
        verify_cmd=verify_cmd,
        authority_refs=auth_refs,
        bdd_criteria=bdd,
        fail_count=fail_count,
        review_rounds=review_rounds,
        goal_title=goal_title,
        anti_goals=anti_goals,
    )
    ec_json = json.dumps(ec, ensure_ascii=False, separators=(",", ":"))
    contract_file.write_text(ec_json + "\n", encoding="utf-8")

    lines = [
        f"Execute Forge parallel unit {uk} ({mode}) on {branch} as {owner} inside worktree {wt} (write_scope: {scope_csv}).",
    ]
    if goal_title:
        lines.append(f"- Goal: {goal_title}")
    if anti_goals:
        lines.append(f"- Anti-goals: {'; '.join(anti_goals)}")
    if task_title:
        lines.append(f"- Task: {tid} — {task_title}")
    if bdd:
        lines.append(f"- BDD: {'; '.join(bdd)}")
    if verify_cmd:
        lines.append(f"- Verify cmd: {verify_cmd}")
    if ec.get("quality_obligations"):
        lines.append(f"- Quality ({ec['role']}): " + " | ".join(ec["quality_obligations"]))
    if ec.get("stage_obligations"):
        lines.append(f"- Stage ({ec['stage_role']}): " + " | ".join(ec["stage_obligations"]))
    lines.append(f"- Anti-exemption: {ec.get('anti_exemption_rule', '')}")
    sp = ec.get("session_policy") or {}
    if sp.get("continuation_rule"):
        lines.append(f"- Session policy: {sp['continuation_rule']}")
    lines.append(
        "Driver-managed contract: do NOT modify authoritative protocol files "
        "(.agents/coordination.json, .agents/lock.json, TASKS.yaml, PROGRESS.jsonl, HANDOFF.md, RELEASE.json) "
        f"or run git commit/push; edit only product/test files within write_scope and write your structured JSON delivery result to {result_file}."
    )
    return "\n".join(lines), ec_json


def _preserve_worker_commit(
    repo_root: Path,
    *,
    gid: str,
    tid: str,
    lease_epoch: int,
    worker_sha: str,
    wt: Path | None = None,
) -> str:
    """Pin a completed worker commit to a durable ref before worktree cleanup."""
    sha = str(worker_sha or "").strip()
    if not sha:
        return ""
    if subprocess.run(["git", "-C", str(repo_root), "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True, check=False).returncode != 0:
        if wt is not None:
            subprocess.run(["git", "-C", str(repo_root), "fetch", "--no-tags", str(wt), sha], capture_output=True, check=False)
    if subprocess.run(["git", "-C", str(repo_root), "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True, check=False).returncode != 0:
        return ""
    safe_gid = re.sub(r"[^A-Za-z0-9._-]+", "_", gid)
    safe_tid = re.sub(r"[^A-Za-z0-9._-]+", "_", tid)
    ref_name = f"refs/forge/preserved/{safe_gid}/{safe_tid}-e{lease_epoch}"
    upd = subprocess.run(
        ["git", "-C", str(repo_root), "update-ref", ref_name, sha],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return ref_name if upd.returncode == 0 else ""


def _resolve_metadata_conflict_in_wt(wt: Path, *, gid: str, tid: str) -> bool:
    """Resolve conflicts ONLY when all unmerged paths are Forge goal metadata files."""
    unmerged_proc = subprocess.run(
        ["git", "-C", str(wt), "diff", "--name-only", "--diff-filter=U"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    unmerged = [u.strip() for u in (unmerged_proc.stdout or "").splitlines() if u.strip()]
    g_prog = f".agents/goals/{gid}/PROGRESS.jsonl"
    g_tasks = f".agents/goals/{gid}/TASKS.yaml"
    g_handoff = f".agents/goals/{gid}/HANDOFF.md"
    allowed = {".agents/coordination.json", g_prog, g_tasks, g_handoff}
    if not unmerged or not all(u in allowed for u in unmerged):
        return False

    def _git_show(spec_ref: str) -> str:
        p = subprocess.run(
            ["git", "-C", str(wt), "show", spec_ref],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return p.stdout or ""

    for u in unmerged:
        if u == ".agents/coordination.json":
            (wt / u).write_text(_git_show(f":2:{u}"), encoding="utf-8")
        elif u == g_handoff:
            ours_h = _git_show(f":2:{u}")
            theirs_h = _git_show(f":3:{u}")
            (wt / u).write_text(theirs_h if len(theirs_h) >= len(ours_h) else ours_h, encoding="utf-8")
        elif u == g_prog:
            ours_l = [l for l in _git_show(f":2:{u}").splitlines() if l.strip()]
            theirs_l = [l for l in _git_show(f":3:{u}").splitlines() if l.strip()]
            seen = set(ours_l)
            merged = list(ours_l) + [l for l in theirs_l if l not in seen]
            (wt / u).write_text(("\n".join(merged) + "\n") if merged else "", encoding="utf-8")
        elif u == g_tasks:
            ours_txt = _git_show(f":2:{u}")
            theirs_txt = _git_show(f":3:{u}")
            t_status = ""
            in_t = False
            for tl in theirs_txt.splitlines():
                if tl.strip().startswith("- id:") and tl.split(":", 1)[1].strip() == tid:
                    in_t = True
                elif tl.strip().startswith("- id:"):
                    in_t = False
                elif in_t and tl.strip().startswith("status:"):
                    t_status = tl.split(":", 1)[1].strip()
                    break
            if t_status:
                out_lines = []
                in_o = False
                for ol in ours_txt.splitlines():
                    if ol.strip().startswith("- id:") and ol.split(":", 1)[1].strip() == tid:
                        in_o = True
                    elif ol.strip().startswith("- id:"):
                        in_o = False
                    if in_o and ol.strip().startswith("status:"):
                        indent = ol[: len(ol) - len(ol.lstrip())]
                        out_lines.append(f"{indent}status: {t_status}")
                        continue
                    out_lines.append(ol)
                (wt / u).write_text("\n".join(out_lines) + "\n", encoding="utf-8")
            else:
                (wt / u).write_text(ours_txt, encoding="utf-8")
        subprocess.run(["git", "-C", str(wt), "add", "--", u], capture_output=True, check=False)
    return True


def _reverify_and_integrate_unit(
    repo_root: Path,
    *,
    wt: Path,
    gid: str,
    tid: str,
    uk: str,
    w_owner: str,
    lease_epoch: int,
    tx_id: str,
    branch: str,
    scope_list: list[str],
    orig_base_sha: str,
    orig_worker_sha: str,
    max_attempts: int = 3,
) -> tuple[bool, str, str, int]:
    """Rebase a completed worker commit onto latest origin/<branch>, re-run native verify_cmd, and integrate."""
    rev_proc = subprocess.run(
        ["git", "-C", str(wt), "rev-list", "--reverse", "--first-parent", f"{orig_base_sha}..{orig_worker_sha}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    commits_to_replay = [c.strip() for c in (rev_proc.stdout or "").splitlines() if c.strip()]
    if not commits_to_replay:
        ref = _preserve_worker_commit(repo_root, gid=gid, tid=tid, lease_epoch=lease_epoch, worker_sha=orig_worker_sha, wt=wt)
        return False, "reverify_no_commits", ref, 1

    last_reason = "reverify_exhausted"
    last_rc = 1
    for attempt in range(1, max(1, max_attempts) + 1):
        fetch_p = subprocess.run(
            ["git", "-C", str(wt), "fetch", "--no-tags", "origin", f"refs/heads/{branch}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if fetch_p.returncode != 0:
            last_reason, last_rc = "reverify_fetch_failed", fetch_p.returncode or 1
            break
        new_base_sha = subprocess.run(
            ["git", "-C", str(wt), "rev-parse", "FETCH_HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        ).stdout.strip()
        if not new_base_sha:
            last_reason, last_rc = "reverify_fetch_failed", 1
            break

        subprocess.run(["git", "-C", str(wt), "cherry-pick", "--abort"], capture_output=True, check=False)
        co_p = subprocess.run(
            ["git", "-C", str(wt), "checkout", "--detach", "--force", new_base_sha],
            capture_output=True,
            check=False,
        )
        subprocess.run(["git", "-C", str(wt), "clean", "-fd", "-e", ".tmp"], capture_output=True, check=False)
        if co_p.returncode != 0:
            last_reason, last_rc = "reverify_checkout_failed", co_p.returncode or 1
            break

        conflict_hit = False
        for csha in commits_to_replay:
            cp = subprocess.run(
                ["git", "-C", str(wt), "cherry-pick", "--no-commit", csha],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if cp.returncode != 0:
                if not _resolve_metadata_conflict_in_wt(wt, gid=gid, tid=tid):
                    subprocess.run(["git", "-C", str(wt), "cherry-pick", "--abort"], capture_output=True, check=False)
                    conflict_hit = True
                    break
        if conflict_hit:
            last_reason, last_rc = "reverify_git_conflict", 1
            break

        # Keep base coordination.json intact; integrate-unit owns authoritative coordination state
        subprocess.run(["git", "-C", str(wt), "checkout", "HEAD", "--", ".agents/coordination.json"], capture_output=True, check=False)

        # Re-run native project verify_cmd on the actual merged candidate
        tasks_p = wt / ".agents" / "goals" / gid / "TASKS.yaml"
        verify_cmd = ""
        if tasks_p.is_file():
            parsed_t = proto.parse_tasks_yaml(tasks_p.read_text(encoding="utf-8"))
            t_obj = next((t for t in (parsed_t.get("tasks") or []) if str(t.get("id") or "").strip() == tid), None)
            if isinstance(t_obj, dict):
                verify_cmd = str(t_obj.get("verify_cmd") or "").strip()
        if verify_cmd:
            vrc, _, _ = _capture_json_call(
                proto.cmd_run_verify,
                wt,
                task_id=tid,
                goal_id=gid,
                owner=w_owner,
                fencing_token=lease_epoch,
                allow_reuse=False,
                as_json=True,
            )
            if vrc != 0:
                last_reason, last_rc = "reverify_failed", vrc or 1
                break

        subprocess.run(["git", "-C", str(wt), "add", "-A"], capture_output=True, check=False)
        commit_p = subprocess.run(
            ["git", "-C", str(wt), "commit", "-m", f"forge(reverify): {uk} [epoch={lease_epoch} attempt={attempt}]"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if commit_p.returncode != 0:
            last_reason, last_rc = "reverify_commit_failed", commit_p.returncode or 1
            break
        reverified_sha = _git_head_sha(wt)
        irc, idata, _ = _capture_json_call(
            proto.cmd_integrate_unit,
            wt,
            goal_id=gid,
            task_id=tid,
            owner=w_owner,
            lease_epoch=lease_epoch,
            tx_id=tx_id,
            worktree=str(wt),
            worker_commit=reverified_sha,
            verified_base_sha=new_base_sha,
            remote="origin",
            branch=branch,
            scope_paths_raw=",".join(scope_list),
            max_cas_retries=5,
            as_json=True,
        )
        if irc == 0:
            print(f"[forge:driver] PARALLEL_REVERIFY_INTEGRATED unit={uk} base={new_base_sha[:12]} attempts={attempt}")
            return True, "INTEGRATED", "", 0
        code = str(idata.get("code") or "")
        if code == "VERIFICATION_DIGEST_DRIFT" and idata.get("requires_reverify"):
            last_reason, last_rc = "reverify_exhausted", irc or 1
            continue
        last_reason, last_rc = code.lower() or "integrate_unit_failed", irc or 1
        break

    preserved_ref = _preserve_worker_commit(
        repo_root,
        gid=gid,
        tid=tid,
        lease_epoch=lease_epoch,
        worker_sha=orig_worker_sha,
        wt=wt,
    )
    return False, last_reason, preserved_ref, last_rc


def _run_parallel_batch(
    repo_root: Path,
    *,
    project_json: dict[str, Any],
    effective_max_workers: int,
    dispatch_base: str,
    dispatch_epoch: int,
    owner: str,
    harness: str,
    harness_cmd: str,
    harness_timeout: int,
    active_procs: set[subprocess.Popen[Any]],
    procs_lock: threading.Lock,
) -> tuple[int, int, int, int]:
    """Run parallel_worktree batch: claim-unit -> concurrent workers -> integrate-unit / release-unit."""
    branch = _integration_branch(repo_root)
    cands = (project_json.get("parallel_candidates") or [])[:effective_max_workers]
    tmp_dir = repo_root / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    pid_tag = os.getpid()
    print(f"[forge:driver] PARALLEL_BATCH_START workers={effective_max_workers}")

    specs: list[dict[str, Any]] = []
    recorded_claims: list[dict[str, Any]] = []
    created_wts: list[Path] = []
    batch_ok = 0
    batch_fail = 0
    batch_timeout_fail = 0
    batch_no_progress_fail = 0
    first_fail_rc = 0

    try:
        # Phase 1: sequentially create detached worktrees and claim per-unit leases
        for idx, c in enumerate(cands, start=1):
            gid = str(c.get("goal_id") or "")
            tid = str(c.get("task_id") or "")
            if not gid or not tid:
                continue
            uk = str(c.get("unit_key") or f"{gid}/{tid}")
            mode = str(c.get("mode") or "IMPLEMENT")
            scope_list = [str(x).strip() for x in (c.get("write_scope") or []) if str(x).strip()]
            scope_csv = ",".join(scope_list)
            w_owner = f"{owner}-w{idx}-e{dispatch_epoch}-{gid}-{tid}"
            wt = tmp_dir / f"wt-worker-{gid}-{tid}-{pid_tag}"
            created_wts.append(wt)
            if wt.exists():
                shutil.rmtree(wt, ignore_errors=True)
            add_wt = subprocess.run(
                ["git", "-C", str(repo_root), "worktree", "add", "--detach", str(wt), dispatch_base],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if add_wt.returncode != 0:
                batch_fail += 1
                first_fail_rc = first_fail_rc or 1
                continue
            crc, cdata, _ = _capture_json_call(
                proto.cmd_claim_unit,
                wt,
                goal_id=gid,
                task_id=tid,
                owner=w_owner,
                remote="origin",
                branch=branch,
                as_json=True,
            )
            lease_epoch = int(cdata.get("lease_epoch", 0) or 0)
            claim_sha = str(cdata.get("commit_sha") or "")
            if crc != 0 or not cdata.get("ok") or lease_epoch <= 0:
                batch_fail += 1
                first_fail_rc = first_fail_rc or (crc or 1)
                continue
            recorded_claims.append(
                {"gid": gid, "tid": tid, "owner": w_owner, "epoch": lease_epoch, "branch": branch}
            )
            if claim_sha:
                subprocess.run(
                    ["git", "-C", str(wt), "checkout", "--detach", claim_sha],
                    capture_output=True,
                    check=False,
                )
            before_sha = _git_head_sha(wt)
            specs.append(
                {
                    "gid": gid,
                    "tid": tid,
                    "uk": uk,
                    "mode": mode,
                    "scope_csv": scope_csv,
                    "scope_list": scope_list,
                    "owner": w_owner,
                    "wt": wt,
                    "epoch": lease_epoch,
                    "before_sha": before_sha,
                }
            )

        # Phase 2: run workers concurrently in isolated worktrees
        results: dict[str, int] = {}
        results_lock = threading.Lock()

        def _worker_thread(spec: dict[str, Any]) -> None:
            wt: Path = spec["wt"]
            gid, tid, uk = spec["gid"], spec["tid"], spec["uk"]
            mode, scope_csv, w_owner = spec["mode"], spec["scope_csv"], spec["owner"]
            lease_epoch, before_sha = spec["epoch"], spec["before_sha"]
            (wt / ".tmp").mkdir(parents=True, exist_ok=True)
            result_file = wt / ".tmp/worker-result.json"
            contract_file = wt / f".tmp/execution-contract-{gid}-{tid}.json"
            for p in (result_file, contract_file):
                p.unlink(missing_ok=True)
            try:
                w_prompt, w_ec_json = _build_parallel_prompt(
                    wt, gid, tid, uk, mode, scope_csv, w_owner, lease_epoch, branch, result_file, contract_file
                )
                w_env = dict(os.environ)
                w_env.update(
                    {
                        "FORGE_DRIVER_MANAGED": "1",
                        "FORGE_RESULT_FILE": str(result_file),
                        "FORGE_GOAL_ID": gid,
                        "FORGE_TASK_ID": tid,
                        "FORGE_WORKTREE_DIR": str(wt),
                        "FORGE_PARALLEL_BATCH": "1",
                        "FORGE_OWNER": w_owner,
                        "FORGE_MODE": mode,
                        "FORGE_CLAIMED_EPOCH": str(lease_epoch),
                        "FORGE_EXPECTED_EPOCH": str(lease_epoch),
                        "FORGE_EXPECTED_BASE": before_sha,
                        "FORGE_WRITE_SCOPE": scope_csv,
                        "FORGE_EXECUTION_CONTRACT": w_ec_json,
                        "FORGE_EXECUTION_CONTRACT_FILE": str(contract_file),
                        "FORGE_PROMPT": w_prompt,
                    }
                )
                argv = _build_harness_argv(harness, harness_cmd, w_prompt)
                wrc, _, _ = _run_harness_subprocess(
                    argv,
                    cwd=wt,
                    env=w_env,
                    timeout_secs=harness_timeout,
                    active_procs=active_procs,
                    procs_lock=procs_lock,
                )
                if wrc != 0:
                    with results_lock:
                        results[uk] = wrc
                    return

                had_result = result_file.is_file()
                msg_file = wt / ".tmp/driver-unit-commit-msg.txt"
                drc, _, _ = _capture_json_call(
                    proto.cmd_deliver_result,
                    wt,
                    result_file=result_file,
                    owner=w_owner,
                    expected_epoch=lease_epoch,
                    base_sha=before_sha,
                    unit_mode=True,
                    goal_id=gid,
                    task_id=tid,
                    unlock=False,
                    write_commit_msg=msg_file,
                    as_json=True,
                )
                if drc != 0:
                    result_file.unlink(missing_ok=True)
                    msg_file.unlink(missing_ok=True)
                    contract_file.unlink(missing_ok=True)
                    st = subprocess.run(
                        ["git", "-C", str(wt), "status", "--porcelain"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        check=False,
                    )
                    if not had_result and not (st.stdout or "").strip() and _git_head_sha(wt) == before_sha:
                        with results_lock:
                            results[uk] = 4
                    else:
                        with results_lock:
                            results[uk] = 1
                    return

                result_file.unlink(missing_ok=True)
                contract_file.unlink(missing_ok=True)
                # Scoped staging in parallel worktree: authoritative files + task write_scope
                grel = f".agents/goals/{gid}"
                auth_set = {
                    ".agents/coordination.json",
                    f"{grel}/TASKS.yaml",
                    f"{grel}/PROGRESS.jsonl",
                    f"{grel}/HANDOFF.md",
                    f"{grel}/RELEASE.json",
                }
                st_u = subprocess.run(
                    ["git", "-C", str(wt), "status", "--porcelain", "-uall"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                stage_paths: list[str] = []
                for ln in (st_u.stdout or "").splitlines():
                    if len(ln) < 4:
                        continue
                    code_xy = ln[:2]
                    raw_f = ln[3:].strip()
                    candidates: list[str] = []
                    if " -> " in raw_f:
                        old_p, new_p = raw_f.split(" -> ", 1)
                        candidates.extend([old_p.strip().strip('"'), new_p.strip().strip('"')])
                    else:
                        candidates.append(raw_f.strip('"'))
                    for rel_f in candidates:
                        rel_norm = rel_f.replace("\\", "/")
                        while rel_norm.startswith("./"):
                            rel_norm = rel_norm[2:]
                        if rel_norm in auth_set or rel_norm.startswith(f"{grel}/evidence/"):
                            stage_paths.append(rel_f)
                        elif spec["scope_list"] and any(proto._matches_glob(rel_norm, pat) for pat in spec["scope_list"]):
                            stage_paths.append(rel_f)
                        elif not spec["scope_list"] and code_xy != "??":
                            stage_paths.append(rel_f)
                if stage_paths:
                    subprocess.run(
                        ["git", "-C", str(wt), "add", "--", *list(dict.fromkeys(stage_paths))],
                        capture_output=True,
                        check=False,
                    )
                if msg_file.is_file():
                    subprocess.run(
                        ["git", "-C", str(wt), "commit", "-F", str(msg_file)],
                        capture_output=True,
                        check=False,
                    )
                    msg_file.unlink(missing_ok=True)
                else:
                    subprocess.run(
                        ["git", "-C", str(wt), "commit", "-m", f"forge(unit): {uk} [epoch={lease_epoch}]"],
                        capture_output=True,
                        check=False,
                    )
                after_sha = _git_head_sha(wt)
                with results_lock:
                    results[uk] = 4 if after_sha == before_sha else 0
            except Exception:
                with results_lock:
                    results[uk] = 1
            finally:
                contract_file.unlink(missing_ok=True)

        threads = [threading.Thread(target=_worker_thread, args=(s,), daemon=True) for s in specs]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Phase 3: sequentially integrate verified units or release failed leases
        for spec in specs:
            wt: Path = spec["wt"]
            gid, tid, uk = spec["gid"], spec["tid"], spec["uk"]
            w_owner, lease_epoch, scope_list = spec["owner"], spec["epoch"], spec["scope_list"]
            wrc = results.get(uk, 1)
            if wrc == 0:
                tx_id = f"tx-{gid}-{tid}-{lease_epoch}-{pid_tag}"
                orig_worker_sha = _git_head_sha(wt)
                irc, idata, _ = _capture_json_call(
                    proto.cmd_integrate_unit,
                    wt,
                    goal_id=gid,
                    task_id=tid,
                    owner=w_owner,
                    lease_epoch=lease_epoch,
                    tx_id=tx_id,
                    worktree=str(wt),
                    remote="origin",
                    branch=branch,
                    scope_paths_raw=",".join(scope_list),
                    max_cas_retries=5,
                    as_json=True,
                )
                if irc == 0:
                    batch_ok += 1
                    continue
                release_reason = "integrate_unit_failed"
                preserved_ref = ""
                fail_rc = irc or 1
                if str(idata.get("code") or "") == "VERIFICATION_DIGEST_DRIFT" and idata.get("requires_reverify"):
                    rev_ok, release_reason, preserved_ref, fail_rc = _reverify_and_integrate_unit(
                        repo_root,
                        wt=wt,
                        gid=gid,
                        tid=tid,
                        uk=uk,
                        w_owner=w_owner,
                        lease_epoch=lease_epoch,
                        tx_id=tx_id,
                        branch=branch,
                        scope_list=scope_list,
                        orig_base_sha=spec["before_sha"],
                        orig_worker_sha=orig_worker_sha,
                    )
                    if rev_ok:
                        batch_ok += 1
                        continue
                else:
                    preserved_ref = _preserve_worker_commit(
                        repo_root,
                        gid=gid,
                        tid=tid,
                        lease_epoch=lease_epoch,
                        worker_sha=orig_worker_sha,
                        wt=wt,
                    )
                if preserved_ref:
                    print(
                        f"[forge:driver] PARALLEL_UNIT_PRESERVED unit={uk} ref={preserved_ref} "
                        f"commit={orig_worker_sha[:12]} reason={release_reason}"
                    )
                _capture_json_call(
                    proto.cmd_release_unit,
                    repo_root,
                    goal_id=gid,
                    task_id=tid,
                    owner=w_owner,
                    lease_epoch=lease_epoch,
                    remote="origin",
                    branch=branch,
                    reason=release_reason,
                    as_json=True,
                )
                batch_fail += 1
                first_fail_rc = first_fail_rc or fail_rc
            else:
                reason = "harness_failed"
                if wrc in (124, 137, 143):
                    reason = "timeout"
                    batch_timeout_fail += 1
                elif wrc == 4:
                    reason = "no_progress_exit_zero"
                    batch_no_progress_fail += 1
                _capture_json_call(
                    proto.cmd_release_unit,
                    repo_root,
                    goal_id=gid,
                    task_id=tid,
                    owner=w_owner,
                    lease_epoch=lease_epoch,
                    remote="origin",
                    branch=branch,
                    reason=reason,
                    as_json=True,
                )
                batch_fail += 1
                first_fail_rc = first_fail_rc or wrc
    finally:
        for wt in created_wts:
            subprocess.run(
                ["git", "-C", str(repo_root), "worktree", "remove", "--force", str(wt)],
                capture_output=True,
                check=False,
            )
            if wt.exists():
                shutil.rmtree(wt, ignore_errors=True)

    if _has_origin(repo_root):
        _sync_integration(repo_root)
    print(f"[forge:driver] PARALLEL_BATCH_DONE ok={batch_ok} fail={batch_fail}")
    print(f"[forge:loop] Parallel worktree batch completed (ok={batch_ok} fail={batch_fail} spawned_workers={effective_max_workers}).")
    return batch_ok, batch_fail, batch_timeout_fail, (124 if batch_timeout_fail > 0 else (4 if batch_no_progress_fail > 0 else (first_fail_rc or 1)))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="forge-loop",
        description="Continuous fresh-session autonomous loop driver for Forge.",
    )
    p.add_argument("--harness", default=os.environ.get("FORGE_HARNESS", ""))
    p.add_argument("--adapter", default=os.environ.get("FORGE_ADAPTER", ""))
    p.add_argument("--owner", default=os.environ.get("FORGE_OWNER", "forge-loop"))
    p.add_argument("--capabilities", default=os.environ.get("FORGE_CAPABILITIES", ""))
    p.add_argument("--inputs-file", default=os.environ.get("FORGE_INPUTS_FILE", ""))
    p.add_argument("--fetch-github", action="store_true", default=os.environ.get("FORGE_FETCH_GITHUB", "0") in ("1", "true"))
    p.add_argument("--max-rounds", "--max-iterations", dest="max_rounds", type=int, default=int(os.environ.get("FORGE_MAX_ROUNDS", "50") or "50"))
    p.add_argument("--max-stall-rounds", dest="max_stall_rounds", type=int, default=int(os.environ.get("FORGE_MAX_STALL_ROUNDS", "3") or "3"))
    p.add_argument("--once", action="store_true")
    p.add_argument("--sleep", dest="sleep_secs", type=float, default=float(os.environ.get("FORGE_SLEEP_SECS", "2") or "2"))
    p.add_argument("--timeout", "--harness-timeout", dest="harness_timeout", type=int, default=int(os.environ.get("FORGE_HARNESS_TIMEOUT", "0") or "0"))
    p.add_argument("--expected-epoch", default="")
    p.add_argument("--expected-task-id", default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--driver-managed", action="store_true", default=os.environ.get("FORGE_DRIVER_MANAGED", "0") in ("1", "true"))
    p.add_argument("--max-workers", default=os.environ.get("FORGE_MAX_WORKERS", "auto"))
    p.add_argument(
        "--enable-experimental-session-continuation",
        action="store_true",
        default=os.environ.get("FORGE_EXPERIMENTAL_SESSION_CONTINUATION", "0") in ("1", "true"),
        help="Opt into experimental (unverified) native CLI session resume for same-role slices.",
    )
    p.add_argument("--parallel", action="store_true")
    p.add_argument("--serial", action="store_true")
    args = p.parse_args(argv)
    if args.once:
        args.max_rounds = 1
    if args.serial:
        args.max_workers = "1"
        args.parallel = False
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    os.chdir(REPO_ROOT)

    harness_cmd = os.environ.get("FORGE_HARNESS_CMD", "")
    harness = str(args.harness or "").strip()
    if not harness:
        if harness_cmd.strip():
            harness = "custom"
        else:
            detected_native = [name for name in SUPPORTED_NATIVE_HARNESSES if shutil.which(name) is not None]
            harness = detected_native[0] if detected_native else "codex"
    adapter = str(args.adapter or "").strip()
    if not adapter:
        if harness in SUPPORTED_NATIVE_HARNESSES:
            adapter = "local-cli"
        elif harness == "dsh":
            adapter = "dsh"
        if adapter and not (REPO_ROOT / ".agents/adapters" / f"{adapter}.md").is_file():
            adapter = ""

    max_failures = int(os.environ.get("FORGE_MAX_CONSECUTIVE_FAILURES", "3") or "3")
    harness_routing = config_policy.load_harness_routing(REPO_ROOT)
    routing_enabled = bool(harness_routing.get("enabled"))

    # Pre-claim harness capability preflight (U6M7-C2): exit 2 cleanly BEFORE claiming any lease!
    if not args.dry_run:
        if routing_enabled:
            all_cands: list[dict[str, Any]] = []
            for _r_name in config_policy.HARNESS_ROUTING_ROLES:
                all_cands.extend(harness_routing.get("roles", {}).get(_r_name, []))
            any_ok = False
            last_pre_err = ""
            for _cand in all_cands:
                ok_c, err_c = preflight_harness(
                    str(_cand.get("harness") or ""),
                    str(_cand.get("cmd") or ""),
                    adapter=str(_cand.get("adapter") or adapter),
                )
                if ok_c:
                    any_ok = True
                    break
                last_pre_err = err_c
            if not any_ok:
                ok_pre, pre_err = preflight_harness(harness, harness_cmd, adapter=adapter)
                if not ok_pre:
                    print(f"[forge:loop] ERROR: {last_pre_err or pre_err}", file=sys.stderr)
                    return 2
        else:
            ok_pre, pre_err = preflight_harness(harness, harness_cmd, adapter=adapter)
            if not ok_pre:
                print(f"[forge:loop] ERROR: {pre_err}", file=sys.stderr)
                return 2
    elif adapter == "connector-3d":
        print("[forge:loop] ERROR: Adapter 'connector-3d' uses Connector transport (.agents/adapters/connector-3d.md), not Native Git forge-loop.", file=sys.stderr)
        return 2

    tmp_dir = REPO_ROOT / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    pid_file = tmp_dir / "forge-loop.pid"
    pid_file.write_text(f"{os.getpid()}\n", encoding="utf-8")

    active_procs: set[subprocess.Popen[Any]] = set()
    procs_lock = threading.Lock()
    stop_event = threading.Event()
    driver_claimed = False
    claimed_goal_id: str | None = None
    interrupted = False

    def _handle_sig(_signum: int, _frame: Any) -> None:
        nonlocal interrupted
        interrupted = True
        stop_event.set()

    old_sigint = signal.signal(signal.SIGINT, _handle_sig)
    old_sigterm = signal.signal(signal.SIGTERM, _handle_sig)

    active_session: dict[str, str] | None = None
    last_harness_rc = 0
    consecutive_failures = 0
    prev_round_fingerprint, consecutive_stalls = _load_stall_state(REPO_ROOT)
    round_num = 0

    try:
        while round_num < args.max_rounds:
            if interrupted:
                return 130
            round_num += 1
            if _has_origin(REPO_ROOT) and not _sync_integration(REPO_ROOT):
                print("[forge:loop] ERROR: Could not match the live origin integration branch.", file=sys.stderr)
                return 1

            cap_list = [x.strip() for x in args.capabilities.split(",") if x.strip()] if args.capabilities else []
            inputs_path = Path(args.inputs_file) if args.inputs_file else None
            d_rc, d_data, d_raw = _capture_json_call(
                proto.cmd_dispatch,
                REPO_ROOT,
                owner=args.owner,
                fixed_owner=True,
                harness=harness,
                adapter=adapter or None,
                capabilities=cap_list,
                inputs_file=inputs_path,
                fetch_github=bool(args.fetch_github),
                driver_managed=bool(args.driver_managed),
                as_json=True,
            )
            if d_rc != 0:
                pa_err = str(d_data.get("project_action") or "")
                rsn_err = str(d_data.get("reason") or "")
                if pa_err == "WRONG_BRANCH":
                    print("[forge:loop] ERROR: Wrong branch. Switch to config.json integration_branch and pull first.", file=sys.stderr)
                    return 1
                if pa_err == "ERROR" and rsn_err:
                    print(f"[forge:driver] ERROR {pa_err}")
                    print(f"[forge:loop] ERROR: {rsn_err}", file=sys.stderr)
                    return 1
                print(f"[forge:loop] ERROR: proto.py dispatch failed (exit={d_rc}).", file=sys.stderr)
                return 1

            if not d_data or not d_data.get("project_action"):
                print("[forge:loop] ERROR: proto.py dispatch returned invalid JSON.", file=sys.stderr)
                return 1

            project_action = str(d_data.get("project_action") or "")
            decision = str(d_data.get("decision") or project_action)
            task_id = str(d_data.get("task_id") or "")
            mode = str(d_data.get("mode") or "")
            execution_mode = str(d_data.get("execution_mode") or "")
            gh_eff = "1" if d_data.get("github_discovery_effective") else "0"
            effective_fetch_github = "1" if (args.fetch_github or gh_eff == "1") else "0"
            dispatch_base = str(d_data.get("base_sha") or "")
            dispatch_epoch = int(d_data.get("expected_epoch", 0) or 0)
            if not args.dry_run:
                round_fingerprint = _compute_progress_fingerprint(
                    REPO_ROOT,
                    project_action,
                    task_id,
                    decision,
                    int(d_data.get("pending_inputs_count", 0) or 0),
                )
                should_stop, consecutive_stalls, stall_reason = evaluate_cross_round_stall(
                    prev_round_fingerprint,
                    round_fingerprint,
                    consecutive_stalls,
                    max_stall_rounds=args.max_stall_rounds,
                )
                prev_round_fingerprint = round_fingerprint
                _save_stall_state(REPO_ROOT, round_fingerprint, consecutive_stalls)
                if should_stop:
                    print(
                        f"[forge:driver] {stall_reason} {project_action} "
                        f"(unchanged for {consecutive_stalls} rounds; task={task_id or '-'})"
                    )
                    return 4
            worker_owner = str(d_data.get("worker_owner") or args.owner)
            active_goal_id = str(d_data.get("active_goal_id") or d_data.get("goal_id") or "")
            rec = d_data.get("execution_recommendation") if isinstance(d_data.get("execution_recommendation"), dict) else {}
            rec_mode = str(rec.get("mode") or "serial")
            rec_workers = int(rec.get("max_workers", 1) or 1)
            par_cands = d_data.get("parallel_candidates") if isinstance(d_data.get("parallel_candidates"), list) else []
            par_count = len(par_cands)

            if args.expected_epoch:
                cur_ep = _read_fencing_token(REPO_ROOT)
                if str(cur_ep) != str(args.expected_epoch):
                    print(f"[forge:loop] STALE_DISPATCH: expected epoch {args.expected_epoch}, actual {cur_ep}. Discard and re-dispatch.", file=sys.stderr)
                    return 3
            if args.expected_task_id and task_id != args.expected_task_id:
                print(f"[forge:loop] STALE_DISPATCH: expected task {args.expected_task_id}, actual '{task_id}' (decision={decision}). Discard and re-dispatch.", file=sys.stderr)
                return 3

            actual_exec_mode = "serial"
            eff_max_workers = 1
            spawned_workers = 0
            fallback_reason = "none"
            is_unified = coordination.is_unified_state(REPO_ROOT)
            has_orig = _has_origin(REPO_ROOT)

            if execution_mode == "AUTO":
                spawned_workers, fallback_reason = 0, "auto_action"
            elif project_action != "EXECUTE_SLICE":
                spawned_workers = 1 if project_action in {"ROLLOVER_ARCHIVE_AND_TRIAGE", "TRIAGE_AND_INIT_GOAL", "RETRY_WRITEBACK", "RELEASE_OR_RECOVER"} else 0
                fallback_reason = "non_slice_action"
            elif args.dry_run:
                spawned_workers, fallback_reason = 0, "dry_run"
            elif args.serial or str(args.max_workers) == "1":
                spawned_workers, fallback_reason = 1, "forced_serial"
            elif not is_unified:
                spawned_workers, fallback_reason = 1, "legacy_state"
            elif not has_orig:
                spawned_workers, fallback_reason = 1, "no_origin_remote"
            elif par_count < 2:
                spawned_workers, fallback_reason = 1, "insufficient_disjoint_candidates"
            elif not args.parallel and rec_mode != "parallel":
                spawned_workers, fallback_reason = 1, "recommended_serial"
            else:
                if not args.max_workers or str(args.max_workers) == "auto":
                    eff_max_workers = rec_workers if rec_workers >= 2 else par_count
                else:
                    eff_max_workers = int(args.max_workers)
                if eff_max_workers > par_count:
                    eff_max_workers = par_count
                if eff_max_workers >= 2:
                    actual_exec_mode = "parallel_worktree"
                    spawned_workers = eff_max_workers
                else:
                    spawned_workers, fallback_reason = 1, "max_workers_le_1"

            print(
                f"[forge:loop] round={round_num} decision={decision} mode={mode} task={task_id} "
                f"goal={active_goal_id} project_action={project_action} execution_mode={execution_mode or 'AGENT'} "
                f"recommended_mode={rec_mode} recommended_workers={rec_workers} "
                f"actual_execution_mode={actual_exec_mode} spawned_workers={spawned_workers} fallback_reason={fallback_reason}"
            )

            # Path 1: parallel_worktree
            if actual_exec_mode == "parallel_worktree":
                if proto.cmd_check_harness_context(REPO_ROOT) != 0:
                    print("[forge:loop] ERROR: AGENT dispatch blocked in this GitHub credential context.", file=sys.stderr)
                    return 1
                ok_cnt, fail_cnt, timeout_cnt, batch_rc = _run_parallel_batch(
                    REPO_ROOT,
                    project_json=d_data,
                    effective_max_workers=eff_max_workers,
                    dispatch_base=dispatch_base,
                    dispatch_epoch=dispatch_epoch,
                    owner=args.owner,
                    harness=harness,
                    harness_cmd=harness_cmd,
                    harness_timeout=args.harness_timeout,
                    active_procs=active_procs,
                    procs_lock=procs_lock,
                )
                if ok_cnt == 0:
                    if timeout_cnt > 0:
                        print("[forge:driver] UNKNOWN_TIMEOUT PARALLEL_BATCH")
                    elif batch_rc == 4:
                        print("[forge:driver] NO_PROGRESS PARALLEL_BATCH")
                    else:
                        print("[forge:driver] HARNESS_FAILED PARALLEL_BATCH")
                    last_harness_rc = batch_rc
                    consecutive_failures += 1
                    if args.max_rounds == 1:
                        return batch_rc
                    if consecutive_failures >= max_failures:
                        print(f"[forge:loop] ERROR: Reached max consecutive parallel batch failures ({max_failures}). Stopping.", file=sys.stderr)
                        return batch_rc
                else:
                    last_harness_rc = 0
                    consecutive_failures = 0
                if args.sleep_secs > 0 and round_num < args.max_rounds:
                    time.sleep(args.sleep_secs)
                continue

            # Path 2: deterministic AUTO (zero LLM calls)
            if execution_mode == "AUTO":
                if args.dry_run:
                    print(f"[forge:loop] DRY_RUN auto ({project_action}): proto.py run-auto --apply --owner '{args.owner}' --json")
                    return 0
                a_rc, a_data, _ = _capture_json_call(
                    proto.cmd_run_auto,
                    REPO_ROOT,
                    apply=True,
                    owner=args.owner,
                    push=_has_origin(REPO_ROOT),
                    inputs_file=inputs_path,
                    fetch_github=bool(args.fetch_github),
                    as_json=True,
                )
                print(f"[forge:driver] AUTO {project_action}")
                if a_rc != 0 or not bool(a_data.get("state_advanced")):
                    print(f"[forge:driver] AUTO_FAILED {project_action}")
                    last_harness_rc = a_rc if a_rc != 0 else 4
                    consecutive_failures += 1
                    print(
                        f"[forge:loop] WARN: Deterministic AUTO ({project_action}) did not advance state "
                        f"(exit={a_rc} advanced={bool(a_data.get('state_advanced'))}, {consecutive_failures}/{max_failures}).",
                        file=sys.stderr,
                    )
                    if args.max_rounds == 1:
                        return last_harness_rc
                    if consecutive_failures >= max_failures:
                        print(f"[forge:loop] ERROR: Reached max consecutive AUTO failures ({max_failures}). Stopping.", file=sys.stderr)
                        return 1
                else:
                    last_harness_rc = 0
                    consecutive_failures = 0
                    print(f"[forge:driver] AUTO_SUCCEEDED {project_action}")
                    print(f"[forge:loop] AUTO action ({project_action}) completed and advanced state without invoking LLM.")
                if consecutive_failures > 0 and round_num < args.max_rounds:
                    print(f"[forge:driver] RETRY {project_action}")
                if args.sleep_secs > 0 and round_num < args.max_rounds:
                    time.sleep(args.sleep_secs)
                continue

            # Path 3: terminal / wait stops
            if project_action == "WRONG_BRANCH":
                print("[forge:loop] ERROR: Wrong branch. Switch to config.json integration_branch and pull first.", file=sys.stderr)
                return 1
            if project_action in {"STOP_REVOKED", "STOP_GOAL_COMPLETED", "WAIT_FOR_WORK", "WAIT_ACTIVE_LEASE", "BLOCKED_GOAL"}:
                print(f"[forge:driver] STOP {project_action}")
                print(f"[forge:loop] Stopping cleanly ({project_action} / {decision}).")
                return 0
            if project_action not in {"ROLLOVER_ARCHIVE_AND_TRIAGE", "TRIAGE_AND_INIT_GOAL", "RETRY_WRITEBACK", "RELEASE_OR_RECOVER", "EXECUTE_SLICE"}:
                print(f"[forge:loop] Unexpected project_action: {project_action} (decision={decision})", file=sys.stderr)
                return 1

            # Path 4: serial AGENT
            prompt = str(d_data.get("worker_prompt") or "")
            exec_contract = d_data.get("execution_contract") if isinstance(d_data.get("execution_contract"), dict) else {}
            session_policy = exec_contract.get("session_policy") if isinstance(exec_contract.get("session_policy"), dict) else {}
            if args.dry_run:
                print(f"[forge:loop] DRY_RUN prompt: {prompt}")
                return 0
            if not prompt or not dispatch_base or _git_head_sha(REPO_ROOT) != dispatch_base:
                print("[forge:loop] STALE_DISPATCH: work package no longer matches local HEAD.", file=sys.stderr)
                return 3
            if proto.cmd_check_harness_context(REPO_ROOT) != 0:
                print("[forge:loop] ERROR: AGENT dispatch blocked in this GitHub credential context.", file=sys.stderr)
                return 1

            active_session, session_env, eff_worker_owner = _compute_session_env(
                active_session,
                session_policy=session_policy,
                goal_id=active_goal_id,
                mode=mode,
                owner=worker_owner,
                epoch=dispatch_epoch,
            )

            _, before_snap, before_snap_raw = _capture_json_call(proto.cmd_snapshot_state, REPO_ROOT, as_json=True)
            result_file = tmp_dir / "worker-result.json"
            contract_file = tmp_dir / f"execution-contract-{task_id or 'project'}-{os.getpid()}.json"
            claimed_epoch = dispatch_epoch
            lock_mode = str(((exec_contract.get("git_protocol") or {}).get("lock_mode")) or "per_slice_remote_cas")

            if args.driver_managed and project_action == "EXECUTE_SLICE" and task_id:
                result_file.unlink(missing_ok=True)
                b_rc, b_data, b_raw = _capture_json_call(
                    proto.cmd_driver_begin,
                    REPO_ROOT,
                    owner=eff_worker_owner,
                    harness=harness,
                    adapter=adapter or "",
                    capabilities=set(cap_list),
                    no_sync=True,
                    no_push=not _has_origin(REPO_ROOT),
                    as_json=True,
                )
                if b_rc != 0 or not b_data.get("ok"):
                    print(f"[forge:loop] ERROR: driver-begin failed for {task_id}: {b_raw}", file=sys.stderr)
                    return 3
                if b_data.get("action") != "DISPATCH":
                    print(f"[forge:driver] STOP {b_data.get('project_action', 'STOP')}")
                    return 0
                driver_claimed = True
                claimed_goal_id = str(b_data.get("goal_id") or active_goal_id or "") or None
                claimed_epoch = int(b_data.get("epoch", dispatch_epoch) or dispatch_epoch)
                dispatch_base = str(b_data.get("base_sha") or b_data.get("commit_sha") or dispatch_base)
                prompt = str(b_data.get("worker_prompt") or prompt)
                if b_data.get("result_file"):
                    result_file = REPO_ROOT / str(b_data["result_file"])
                if isinstance(b_data.get("session_policy"), dict):
                    session_policy = b_data["session_policy"]
                if isinstance(b_data.get("result_template"), dict):
                    exec_contract.setdefault("delivery_contract", {})["result_template"] = b_data["result_template"]
                eff_worker_owner = str(b_data.get("owner") or eff_worker_owner)
                active_session, session_env, eff_worker_owner = _compute_session_env(
                    active_session,
                    session_policy=session_policy,
                    goal_id=claimed_goal_id or active_goal_id,
                    mode=mode,
                    owner=eff_worker_owner,
                    epoch=claimed_epoch,
                )

            ec_json = json.dumps(exec_contract, ensure_ascii=False, separators=(",", ":"))
            contract_file.write_text(ec_json + "\n", encoding="utf-8")

            native_sc_enabled = bool(
                getattr(args, "enable_experimental_session_continuation", False)
                or config_policy.is_session_continuation_enabled(REPO_ROOT)
            )
            is_session_reuse = session_env.get("FORGE_SESSION_REUSE") == "1" and active_session is not None
            used_native_sid = (
                (active_session.get("native_session_id") or None)
                if (native_sc_enabled and is_session_reuse)
                else None
            )

            env = dict(os.environ)
            env.update(
                {
                    "FORGE_PROMPT": prompt,
                    "FORGE_PROJECT_ACTION": project_action,
                    "FORGE_DECISION": decision,
                    "FORGE_GOAL_ID": active_goal_id,
                    "FORGE_TASK_ID": task_id,
                    "FORGE_MODE": mode,
                    "FORGE_OWNER": eff_worker_owner,
                    "FORGE_ADAPTER": adapter,
                    "FORGE_CAPABILITIES": args.capabilities,
                    "FORGE_INPUTS_FILE": args.inputs_file,
                    "FORGE_FETCH_GITHUB": effective_fetch_github,
                    "FORGE_EXPECTED_EPOCH": str(dispatch_epoch),
                    "FORGE_EXPECTED_BASE": dispatch_base,
                    "FORGE_EXPECTED_TASK_ID": task_id,
                    "FORGE_EXECUTION_CONTRACT": ec_json,
                    "FORGE_EXECUTION_CONTRACT_FILE": str(contract_file),
                    "FORGE_LOCK_MODE": lock_mode,
                    "FORGE_DRIVER_MANAGED": "1" if args.driver_managed else "0",
                    "FORGE_RESULT_FILE": str(result_file),
                    "FORGE_CLAIMED_EPOCH": str(claimed_epoch),
                    "FORGE_NATIVE_SESSION_ID": used_native_sid or "",
                    **session_env,
                }
            )

            print(f"[forge:driver] AGENT {project_action}")
            if routing_enabled:
                r_role = config_policy.classify_harness_routing_role(mode, task_id=task_id, project_action=project_action)
                r_candidates = config_policy.resolve_harness_queue(
                    harness_routing,
                    r_role,
                    default_harness=harness,
                    default_cmd=harness_cmd,
                    default_adapter=adapter,
                )

                def _run_cand(cand: dict[str, Any]) -> tuple[int, bool, str]:
                    c_harness = str(cand.get("harness") or harness)
                    c_cmd = str(cand.get("cmd") or "")
                    c_timeout = int(cand.get("timeout") or args.harness_timeout or 0)
                    c_env = dict(env)
                    c_env["FORGE_SELECTED_HARNESS"] = c_harness
                    c_env["FORGE_ROUTING_ROLE"] = r_role
                    c_argv = _build_harness_argv(
                        c_harness,
                        c_cmd,
                        prompt,
                        session_reuse=(is_session_reuse and c_harness == harness),
                        native_session_id=(used_native_sid if c_harness == harness else None),
                    )
                    return _run_harness_subprocess(
                        c_argv,
                        cwd=REPO_ROOT,
                        env=c_env,
                        timeout_secs=c_timeout,
                        active_procs=active_procs,
                        procs_lock=procs_lock,
                        stop_event=stop_event,
                        capture_stdout=True,
                        merge_stderr=True,
                    )

                h_rc, timed_out, captured_stdout, routing_audit = run_with_harness_failover(
                    REPO_ROOT,
                    role=r_role,
                    candidates=r_candidates,
                    failover_on=list(harness_routing.get("failover_on") or config_policy.DEFAULT_FAILOVER_TRIGGERS),
                    max_timeouts_before_failover=int(harness_routing.get("max_timeouts_before_failover") or 2),
                    run_fn=_run_cand,
                    goal_id=claimed_goal_id or active_goal_id,
                    task_id=task_id,
                    epoch=claimed_epoch,
                    owner=eff_worker_owner,
                    record_audit=True,
                    routing_enabled=True,
                )
                print(
                    f"[forge:loop] routing role={routing_audit['routing_role']} "
                    f"selected={routing_audit['selected_harness']} "
                    f"failover={routing_audit['failover_triggered']} "
                    f"reason={routing_audit['failover_reason'] or 'none'}"
                )
            else:
                argv_run = _build_harness_argv(
                    harness,
                    harness_cmd,
                    prompt,
                    session_reuse=is_session_reuse,
                    native_session_id=used_native_sid,
                )
                h_rc, timed_out, captured_stdout = _run_harness_subprocess(
                    argv_run,
                    cwd=REPO_ROOT,
                    env=env,
                    timeout_secs=args.harness_timeout,
                    active_procs=active_procs,
                    procs_lock=procs_lock,
                    stop_event=stop_event,
                    capture_stdout=is_session_reuse,
                )
            contract_file.unlink(missing_ok=True)

            if interrupted:
                return 130

            if h_rc != 0:
                if used_native_sid and active_session is not None:
                    active_session.pop("native_session_id", None)
                    print(
                        f"[forge:loop] WARN: Native session resume failed (harness={harness}, session_id={used_native_sid}, exit={h_rc}); cleared native_session_id for fresh recovery on next round.",
                        file=sys.stderr,
                    )
                _, cls_data, _ = _capture_json_call(
                    proto.cmd_classify_failure,
                    exit_code=h_rc,
                    message="timeout" if timed_out else "",
                    context=project_action,
                    as_json=True,
                )
                fail_class = str(cls_data.get("failure_class") or ("unknown_timeout" if timed_out else "logic"))
                if fail_class == "unknown_timeout" or timed_out:
                    print(f"[forge:driver] UNKNOWN_TIMEOUT {project_action}")
                    # Unknown-timeout reconciliation: release driver-held lease cleanly without incrementing logic fail_count
                    if driver_claimed:
                        _driver_release_lock(REPO_ROOT, goal_id=claimed_goal_id)
                        driver_claimed = False
                        claimed_goal_id = None
                    last_harness_rc = h_rc
                    print(f"[forge:loop] WARN: Harness timed out (exit={h_rc}, class=unknown_timeout); lease reconciled without incrementing logic fail_count.", file=sys.stderr)
                    if args.max_rounds == 1:
                        return h_rc
                    continue

                print(f"[forge:driver] HARNESS_FAILED {project_action}")
                if driver_claimed:
                    _driver_release_lock(REPO_ROOT, goal_id=claimed_goal_id)
                    driver_claimed = False
                    claimed_goal_id = None
                last_harness_rc = h_rc
                consecutive_failures += 1
                print(
                    f"[forge:loop] WARN: Harness exited with code {h_rc} (class={fail_class}, {consecutive_failures}/{max_failures} consecutive failures).",
                    file=sys.stderr,
                )
                if args.max_rounds == 1:
                    return h_rc
                if consecutive_failures >= max_failures:
                    print(f"[forge:loop] ERROR: Reached max consecutive harness failures ({max_failures}). Stopping.", file=sys.stderr)
                    return 1
            else:
                if native_sc_enabled and is_session_reuse and active_session is not None and captured_stdout:
                    extracted_sid = _extract_native_session_id("custom" if harness_cmd.strip() else harness, captured_stdout)
                    if extracted_sid:
                        active_session["native_session_id"] = extracted_sid
                if args.driver_managed and project_action == "EXECUTE_SLICE" and task_id and driver_claimed:
                    s_rc, s_data, s_raw = _capture_json_call(
                        proto.cmd_driver_settle,
                        REPO_ROOT,
                        result_file=str(result_file),
                        owner=eff_worker_owner,
                        expected_epoch=claimed_epoch,
                        task_id=task_id,
                        goal_id=claimed_goal_id,
                        no_push=not _has_origin(REPO_ROOT),
                        as_json=True,
                    )
                    if s_rc != 0 or not s_data.get("ok"):
                        print(f"[forge:loop] ERROR: Driver post-settlement driver-settle failed for {task_id}: {s_raw}", file=sys.stderr)
                        result_file.unlink(missing_ok=True)
                        if driver_claimed:
                            _driver_release_lock(REPO_ROOT, goal_id=claimed_goal_id)
                            driver_claimed = False
                            claimed_goal_id = None
                        last_harness_rc = 4
                        consecutive_failures += 1
                        if args.max_rounds == 1:
                            return 4
                        continue
                    result_file.unlink(missing_ok=True)
                    driver_claimed = False
                    claimed_goal_id = None

                p_rc, _, _ = _capture_json_call(
                    proto.cmd_verify_progress,
                    REPO_ROOT,
                    before_json=before_snap_raw or json.dumps(before_snap),
                    task_id=task_id,
                    owner=eff_worker_owner,
                    require_remote=_has_origin(REPO_ROOT),
                    as_json=True,
                )
                if p_rc != 0:
                    last_harness_rc = 4
                    print(f"[forge:driver] NO_PROGRESS {project_action}")
                    consecutive_failures += 1
                    print(
                        f"[forge:loop] WARN: NO_PROGRESS_EXIT_ZERO — Harness exited 0 without advancing Git or protocol state ({consecutive_failures}/{max_failures}).",
                        file=sys.stderr,
                    )
                    if args.max_rounds == 1:
                        return 4
                    if consecutive_failures >= max_failures:
                        print(f"[forge:loop] ERROR: Reached max consecutive no-progress/harness failures ({max_failures}). Stopping.", file=sys.stderr)
                        return 1
                else:
                    last_harness_rc = 0
                    consecutive_failures = 0

            if consecutive_failures > 0 and round_num < args.max_rounds:
                print(f"[forge:driver] RETRY {project_action}")
            if args.sleep_secs > 0 and round_num < args.max_rounds:
                time.sleep(args.sleep_secs)

        if last_harness_rc != 0:
            print(f"[forge:loop] ERROR: Exiting with last harness failure code {last_harness_rc} after {args.max_rounds} rounds.", file=sys.stderr)
            return last_harness_rc
        print(f"[forge:loop] Reached max rounds ({args.max_rounds}).")
        return 0
    finally:
        if driver_claimed:
            _driver_release_lock(REPO_ROOT, goal_id=claimed_goal_id)
        pid_file.unlink(missing_ok=True)
        signal.signal(signal.SIGINT, old_sigint)
        signal.signal(signal.SIGTERM, old_sigterm)


if __name__ == "__main__":
    raise SystemExit(main())
