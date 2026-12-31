"""Multi-signal subprocess liveness and real stall detection for Forge (W531-C3).

Stack-neutral, cross-platform monitor that distinguishes genuine hangs / infinite
loops from legitimate silent work (deep model reasoning, silent builds, long test
suites) without ever relying on a blunt short stdout-silence kill timer.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

STRUCTURED_EVENT_HARNESSES = frozenset({"codex", "claude", "opencode", "dsh"})
_BENIGN_REPEAT_KINDS = frozenset({"lifecycle", "heartbeat", "tool_unbounded"})
_VOLATILE_EVENT_KEYS = frozenset({
    "id",
    "call_id",
    "tool_use_id",
    "event_id",
    "timestamp",
    "ts",
    "time",
    "created_at",
    "seq",
    "sequence",
    "index",
    "session_id",
    "thread_id",
    "turn_id",
    "request_id",
    "type",
    "event",
    "kind",
    "tool_name",
    "name",
})
_FATAL_SESSION_ERROR_TOKENS = (
    "session not found",
    "invalid session",
    "unknown session",
    "session expired",
    "resume failed",
    "cannot resume",
    "corrupt session",
    "no such session",
)
_MAX_SUMMARY_LEN = 160


def harness_supports_structured_events(harness: str, *, custom_cmd: str = "") -> bool:
    """Capability detection: report whether the selected harness emits structured JSONL events."""
    if str(custom_cmd or "").strip():
        return False
    return str(harness or "").strip().lower() in STRUCTURED_EVENT_HARNESSES


def resolve_liveness_config(
    env: dict[str, str],
    *,
    harness: str = "",
    custom_cmd: str = "",
) -> tuple[float, int, bool]:
    """Resolve (stall_timeout_secs, repeat_stall_threshold, structured_events) for production call sites."""
    try:
        stall_secs = max(0.0, float(env.get("FORGE_STALL_TIMEOUT", "0") or "0"))
    except ValueError:
        stall_secs = 0.0
    try:
        repeat_thresh = max(0, int(env.get("FORGE_REPEAT_STALL_THRESHOLD", "0") or "0"))
    except ValueError:
        repeat_thresh = 0
    eff_harness = harness or str(env.get("FORGE_HARNESS", "") or "")
    eff_custom = custom_cmd or str(env.get("FORGE_HARNESS_CMD", "") or "")
    structured = harness_supports_structured_events(eff_harness, custom_cmd=eff_custom)
    return stall_secs, repeat_thresh, structured


def _truncate(text: str, limit: int = _MAX_SUMMARY_LEN) -> str:
    clean = " ".join(str(text or "").split())
    return clean if len(clean) <= limit else clean[: limit - 3] + "..."


@dataclass(frozen=True)
class StreamEvent:
    kind: str
    summary: str
    raw_type: str


def parse_harness_stream_line(line: str) -> StreamEvent | None:
    """Parse a JSONL or plain output line into a normalized liveness StreamEvent."""
    stripped = str(line or "").strip()
    if not stripped:
        return None
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            payload = json.loads(stripped)
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            raw_type = str(payload.get("type") or payload.get("event") or payload.get("kind") or "").strip().lower()
            if raw_type in {"heartbeat", "ping", "keepalive"}:
                return StreamEvent("heartbeat", raw_type, raw_type)
            if raw_type in {"step_start", "step_finish", "session_start", "thread.started", "turn.started", "turn.completed"}:
                return StreamEvent("lifecycle", _truncate(str(payload.get("status") or payload.get("reason") or raw_type)), raw_type)
            if raw_type in {"error", "turn.failed", "failed"} or payload.get("is_error") is True:
                msg = str(payload.get("message") or payload.get("error") or payload.get("detail") or raw_type)
                return StreamEvent("error", _truncate(msg), raw_type or "error")
            if raw_type in {"exit", "done", "session_end", "complete", "result"}:
                return StreamEvent("exit", _truncate(str(payload.get("status") or payload.get("subtype") or raw_type)), raw_type)
            if "tool" in raw_type or payload.get("tool_name") or payload.get("name"):
                name = str(payload.get("tool_name") or payload.get("name") or raw_type)
                semantic = {
                    k: v
                    for k, v in payload.items()
                    if k not in _VOLATILE_EVENT_KEYS and v is not None and v != "" and v != {} and v != []
                }
                if not semantic:
                    return StreamEvent("tool_unbounded", _truncate(name), raw_type or "tool")
                arg_raw = json.dumps(semantic, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                arg_sig = hashlib.sha256(arg_raw.encode("utf-8", errors="replace")).hexdigest()[:16]
                return StreamEvent("tool", _truncate(f"{name}:{arg_sig}"), raw_type or "tool")
            text = str(payload.get("text") or payload.get("summary") or payload.get("status") or raw_type or "json_event")
            semantic_ev = {
                k: v
                for k, v in payload.items()
                if k not in _VOLATILE_EVENT_KEYS and v is not None and v != "" and v != {} and v != []
            }
            if semantic_ev:
                ev_raw = json.dumps(semantic_ev, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                ev_sig = hashlib.sha256(ev_raw.encode("utf-8", errors="replace")).hexdigest()[:16]
                return StreamEvent("event", _truncate(f"{text}:{ev_sig}"), raw_type or "event")
            return StreamEvent("event", _truncate(text), raw_type or "event")
    return StreamEvent("plain_text", _truncate(stripped), "plain_text")


class StructuredEventTracker:
    """Tracks harness output liveness and detects repetitive logical infinite loops."""

    def __init__(self, *, repeat_stall_threshold: int = 0) -> None:
        self._repeat_threshold = int(repeat_stall_threshold or 0)
        self._event_count = 0
        self._error_count = 0
        self._exited = False
        self._last_sig: tuple[str, str] | None = None
        self._recent_sigs: list[tuple[str, str]] = []
        self._repeat_run = 0
        self._max_repeat_run = 0
        self._loop_stalled = False

    def feed_line(self, line: str) -> StreamEvent | None:
        ev = parse_harness_stream_line(line)
        if ev is None:
            return None
        self._event_count += 1
        if ev.kind == "error":
            self._error_count += 1
        if ev.kind == "exit":
            self._exited = True
        if ev.kind not in _BENIGN_REPEAT_KINDS:
            sig = (ev.kind, ev.summary)
            if sig == self._last_sig:
                self._repeat_run += 1
            else:
                self._last_sig = sig
                self._repeat_run = 1
            if self._repeat_run > self._max_repeat_run:
                self._max_repeat_run = self._repeat_run
            self._recent_sigs.append(sig)
            if len(self._recent_sigs) > 64:
                self._recent_sigs = self._recent_sigs[-64:]
            if self._repeat_threshold >= 2 and self._repeat_run >= self._repeat_threshold:
                self._loop_stalled = True
            elif self._repeat_threshold >= 2 and len(self._recent_sigs) >= 2 * self._repeat_threshold:
                tail = self._recent_sigs[-(2 * self._repeat_threshold) :]
                a, b = tail[0], tail[1]
                if a != b and all(tail[i] == (a if i % 2 == 0 else b) for i in range(len(tail))):
                    self._loop_stalled = True
                    self._max_repeat_run = max(self._max_repeat_run, self._repeat_threshold)
        return ev

    def reset_repeat_state(self) -> None:
        """Reset repeat-loop tracking when independent workspace progress is observed."""
        self._last_sig = None
        self._recent_sigs.clear()
        self._repeat_run = 0
        self._loop_stalled = False

    @property
    def loop_stalled(self) -> bool:
        return self._loop_stalled

    @property
    def event_count(self) -> int:
        return self._event_count

    @property
    def max_repeat_run(self) -> int:
        return self._max_repeat_run


@dataclass(frozen=True)
class ProcessTreeSample:
    supported: bool
    alive: bool
    descendant_count: int
    total_cpu_ticks: int


def probe_process_tree_activity(root_pid: int) -> ProcessTreeSample:
    """Inspect OS process tree CPU ticks and descendant count without external packages."""
    if root_pid <= 0:
        return ProcessTreeSample(False, False, 0, 0)
    proc_root = Path("/proc")
    if proc_root.is_dir():
        children: dict[int, list[int]] = {}
        cpu_by_pid: dict[int, int] = {}
        live_pids: set[int] = set()
        try:
            for entry in proc_root.iterdir():
                if not entry.name.isdigit():
                    continue
                pid = int(entry.name)
                try:
                    stat_txt = (entry / "stat").read_text(encoding="ascii", errors="ignore")
                except OSError:
                    continue
                rparen = stat_txt.rfind(")")
                if rparen < 0:
                    continue
                fields = stat_txt[rparen + 2 :].split()
                if len(fields) < 13:
                    continue
                try:
                    ppid = int(fields[1])
                    utime = int(fields[11])
                    stime = int(fields[12])
                except ValueError:
                    continue
                live_pids.add(pid)
                children.setdefault(ppid, []).append(pid)
                cpu_by_pid[pid] = utime + stime
        except OSError:
            return ProcessTreeSample(False, False, 0, 0)
        if root_pid not in live_pids:
            return ProcessTreeSample(True, False, 0, 0)
        visited: set[int] = set()
        stack = [root_pid]
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            stack.extend(children.get(cur, ()))
        total_cpu = sum(cpu_by_pid.get(p, 0) for p in visited)
        return ProcessTreeSample(True, True, max(0, len(visited) - 1), total_cpu)

    if sys.platform != "win32":
        try:
            def _parse_ps_cpu_secs(raw: str) -> int:
                days = 0
                txt = raw.strip()
                if "-" in txt:
                    d_part, txt = txt.split("-", 1)
                    days = int(d_part) if d_part.isdigit() else 0
                segs = txt.split(":")
                try:
                    if len(segs) == 3:
                        return days * 86400 + int(segs[0]) * 3600 + int(segs[1]) * 60 + int(float(segs[2]))
                    if len(segs) == 2:
                        return days * 86400 + int(segs[0]) * 60 + int(float(segs[1]))
                except ValueError:
                    return 0
                return 0

            res = subprocess.run(
                ["ps", "-eo", "pid=,ppid=,time="],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2.0,
                check=False,
            )
            if res.returncode == 0:
                children_ps: dict[int, list[int]] = {}
                cpu_ps: dict[int, int] = {}
                live_ps: set[int] = set()
                for row in res.stdout.splitlines():
                    parts = row.split()
                    if len(parts) >= 3 and parts[0].isdigit() and parts[1].isdigit():
                        p, pp = int(parts[0]), int(parts[1])
                        live_ps.add(p)
                        children_ps.setdefault(pp, []).append(p)
                        cpu_ps[p] = _parse_ps_cpu_secs(parts[2])
                if root_pid not in live_ps:
                    return ProcessTreeSample(True, False, 0, 0)
                visited_ps: set[int] = set()
                stack_ps = [root_pid]
                while stack_ps:
                    cur = stack_ps.pop()
                    if cur in visited_ps:
                        continue
                    visited_ps.add(cur)
                    stack_ps.extend(children_ps.get(cur, ()))
                return ProcessTreeSample(
                    True, True, max(0, len(visited_ps) - 1), sum(cpu_ps.get(p, 0) for p in visited_ps)
                )
        except (OSError, subprocess.SubprocessError):
            pass
    return ProcessTreeSample(False, True, 0, 0)


def probe_workspace_fingerprint(cwd: Path) -> str:
    """Lightweight fingerprint of workspace file mtimes/git status to detect silent file edits."""
    try:
        st = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.0,
            check=False,
        )
        if st.returncode == 0:
            lines = sorted(ln for ln in st.stdout.splitlines() if ln.strip())
            parts: list[str] = []
            for ln in lines[:64]:
                rel = ln[3:].strip().split(" -> ")[-1]
                fpath = cwd / rel
                mtime_ns = 0
                size = 0
                try:
                    if fpath.is_file():
                        s = fpath.stat()
                        mtime_ns = int(s.st_mtime_ns)
                        size = int(s.st_size)
                except OSError:
                    pass
                parts.append(f"{ln}|{size}|{mtime_ns}")
            return hashlib.sha256("\n".join(parts).encode("utf-8", errors="ignore")).hexdigest()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


@dataclass(frozen=True)
class LivenessDecision:
    action: str  # "continue" | "terminate_wall_clock" | "terminate_loop" | "terminate_stall"
    reason: str
    descendant_count: int = 0
    cpu_delta: int = 0
    workspace_changed: bool = False


class MultiSignalLivenessMonitor:
    """Layered liveness monitor combining stream events, process-tree CPU/descendants, and workspace edits."""

    def __init__(
        self,
        *,
        pid: int,
        cwd: Path,
        wall_timeout_secs: float = 0.0,
        stall_timeout_secs: float = 0.0,
        repeat_stall_threshold: int = 0,
        probe_interval_secs: float = 1.0,
        start_time: float | None = None,
    ) -> None:
        self._pid = int(pid)
        self._cwd = cwd
        self._wall_timeout = max(0.0, float(wall_timeout_secs or 0.0))
        self._stall_timeout = max(0.0, float(stall_timeout_secs or 0.0))
        self._probe_interval = max(0.05, float(probe_interval_secs or 1.0))
        self._start = time.monotonic() if start_time is None else float(start_time)
        self._last_output_ts = self._start
        self._last_activity_ts = self._start
        self._last_probe_ts = self._start
        self._tracker = StructuredEventTracker(repeat_stall_threshold=repeat_stall_threshold)
        self._lock = threading.Lock()
        initial_proc = probe_process_tree_activity(self._pid) if self._stall_timeout > 0 else ProcessTreeSample(False, True, 0, 0)
        self._last_cpu_ticks = initial_proc.total_cpu_ticks
        self._last_ws_fp = probe_workspace_fingerprint(self._cwd) if self._stall_timeout > 0 else ""

    def on_output_line(self, line: str, *, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            ev = self._tracker.feed_line(line)
            if ev is not None:
                self._last_output_ts = ts
                self._last_activity_ts = ts

    def evaluate(self, *, now: float | None = None) -> LivenessDecision:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if self._wall_timeout > 0 and (ts - self._start) >= self._wall_timeout:
                return LivenessDecision("terminate_wall_clock", f"wall_clock_exceeded({self._wall_timeout:.1f}s)")
            if self._tracker.loop_stalled:
                return LivenessDecision(
                    "terminate_loop",
                    f"logical_repeat_loop(repeats={self._tracker.max_repeat_run})",
                )
            if self._stall_timeout <= 0:
                return LivenessDecision("continue", "stall_detection_disabled")
            silent_for = ts - self._last_output_ts
            if silent_for < self._probe_interval:
                return LivenessDecision("continue", "active_recent_output")
            if silent_for < self._stall_timeout and (ts - self._last_probe_ts) < self._probe_interval:
                return LivenessDecision("continue", "active_recent_output")

            self._last_probe_ts = ts
            sample = probe_process_tree_activity(self._pid)
            if not sample.supported:
                # Fail open when OS process-tree telemetry is unavailable (e.g. Windows):
                # never falsely kill silent active builds; rely on wall_clock_timeout instead.
                return LivenessDecision("continue", "os_probe_unsupported_fail_open")
            cpu_delta = max(0, sample.total_cpu_ticks - self._last_cpu_ticks)
            self._last_cpu_ticks = sample.total_cpu_ticks
            ws_fp = probe_workspace_fingerprint(self._cwd)
            ws_changed = bool(ws_fp and ws_fp != self._last_ws_fp)
            if ws_fp:
                self._last_ws_fp = ws_fp

            if ws_changed:
                self._tracker.reset_repeat_state()
            if cpu_delta > 0 or sample.descendant_count > 0 or ws_changed:
                self._last_activity_ts = ts
                return LivenessDecision(
                    "continue",
                    "active_silent_work",
                    descendant_count=sample.descendant_count,
                    cpu_delta=cpu_delta,
                    workspace_changed=ws_changed,
                )

            inactive_for = ts - self._last_activity_ts
            if inactive_for >= self._stall_timeout:
                return LivenessDecision(
                    "terminate_stall",
                    f"confirmed_stall(inactive={inactive_for:.1f}s,descendants=0,cpu_delta=0,ws_changed=False)",
                    descendant_count=0,
                    cpu_delta=0,
                    workspace_changed=False,
                )
            return LivenessDecision("continue", "within_stall_grace_window")


def handle_session_on_harness_failure(
    active_session: dict[str, Any] | None,
    active_session_home: Path | None,
    active_session_role: str,
    *,
    harness: str,
    harness_cmd: str,
    rc: int,
    timed_out: bool,
    captured_stdout: str,
    native_sc_enabled: bool,
    is_session_reuse: bool,
    extract_sid_fn: Any = None,
    max_recoverable_failures: int = 1,
) -> tuple[Path | None, str, bool, str]:
    """Preserve native session ID and worker home on first recoverable failure; cold-reset only when unrecoverable."""
    if (
        native_sc_enabled
        and is_session_reuse
        and active_session is not None
        and captured_stdout
        and callable(extract_sid_fn)
    ):
        extracted = extract_sid_fn("custom" if str(harness_cmd or "").strip() else harness, captured_stdout)
        if extracted:
            active_session["native_session_id"] = extracted

    low_out = str(captured_stdout or "").lower()
    fatal_session_err = any(tok in low_out for tok in _FATAL_SESSION_ERROR_TOKENS)
    prev_failures = int((active_session or {}).get("consecutive_failures") or 0)
    is_recoverable = (
        active_session is not None
        and not fatal_session_err
        and prev_failures < max(1, int(max_recoverable_failures))
        and (bool(timed_out) or int(rc) == 124 or int(rc) > 0)
    )
    if is_recoverable and active_session is not None:
        active_session["consecutive_failures"] = prev_failures + 1
        return active_session_home, active_session_role, True, "recoverable_failure_preserved"

    if active_session is not None:
        active_session.pop("native_session_id", None)
        active_session["consecutive_failures"] = 0
    if active_session_home is not None:
        shutil.rmtree(active_session_home, ignore_errors=True)
    reason = "fatal_session_error" if fatal_session_err else "repeated_session_failure"
    return None, "", False, reason
