# contract: W531-C3
"""W531-C3: Multi-signal real stall detection & recoverable execution tests."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import liveness_ops  # noqa: E402


def _load_forge_loop():
    spec = importlib.util.spec_from_file_location("forge_loop_w531_c3", RUNTIME_SCRIPTS / "forge-loop.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_adapter_capability_detection_and_custom_harness_fallback():
    assert liveness_ops.harness_supports_structured_events("codex") is True
    assert liveness_ops.harness_supports_structured_events("claude") is True
    assert liveness_ops.harness_supports_structured_events("opencode") is True
    assert liveness_ops.harness_supports_structured_events("dsh") is True
    # Custom FORGE_HARNESS_CMD and generic harnesses fall back cleanly to OS/workspace signals
    assert liveness_ops.harness_supports_structured_events("codex", custom_cmd="./my_wrapper.sh") is False
    assert liveness_ops.harness_supports_structured_events("generic") is False


def test_structured_event_tracker_detects_repeat_loop_but_ignores_heartbeats():
    tracker = liveness_ops.StructuredEventTracker(repeat_stall_threshold=3)
    # Benign heartbeats repeated 10 times MUST NOT trigger logical stall
    for _ in range(10):
        tracker.feed_line('{"type":"heartbeat"}')
    assert tracker.loop_stalled is False

    # 3 consecutive identical error events MUST trigger logical stall
    tracker.feed_line('{"type":"error","message":"rate limit 429"}')
    tracker.feed_line('{"type":"error","message":"rate limit 429"}')
    assert tracker.loop_stalled is False
    tracker.feed_line('{"type":"error","message":"rate limit 429"}')
    assert tracker.loop_stalled is True


def test_silent_active_build_with_child_process_is_not_falsely_killed(tmp_path: Path):
    """Positive: A completely silent process running an active child/CPU work MUST NOT be killed."""
    fl = _load_forge_loop()
    # Spawns a silent child process that burns CPU briefly across ~1.6s (> 2x stall_timeout_secs=0.7s)
    script = tmp_path / "silent_build.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import time; end=time.monotonic()+1.6; x=0\\nwhile time.monotonic()<end: x+=1'])\n"
        "raise SystemExit(child.wait())\n",
        encoding="utf-8",
    )
    t0 = time.monotonic()
    rc, timed_out, _ = fl._run_harness_subprocess(
        [sys.executable, str(script)],
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_secs=15,
        stall_timeout_secs=0.7,
        capture_stdout=True,
    )
    elapsed = time.monotonic() - t0
    assert rc == 0
    assert timed_out is False
    assert elapsed >= 1.4


def test_true_silent_hang_is_detected_terminated_and_preserves_workspace_state(tmp_path: Path):
    """Negative: A truly hung idle process (zero stdout, zero descendants, zero CPU, zero file writes)
    MUST be terminated promptly before wall-clock timeout while preserving partial workspace files."""
    fl = _load_forge_loop()
    partial_file = tmp_path / "partial_work.txt"
    script = tmp_path / "true_hang.py"
    script.write_text(
        f"from pathlib import Path; import time\n"
        f"Path({str(partial_file)!r}).write_text('saved before hang\\n', encoding='utf-8')\n"
        f"time.sleep(30)\n",
        encoding="utf-8",
    )
    t0 = time.monotonic()
    rc, timed_out, _ = fl._run_harness_subprocess(
        [sys.executable, str(script)],
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_secs=20,
        stall_timeout_secs=0.9,
        capture_stdout=True,
    )
    elapsed = time.monotonic() - t0
    assert timed_out is True
    assert rc == 124
    # Terminated far earlier than the 20s wall-clock ceiling
    assert elapsed < 8.0
    # Partial workspace work is preserved for recoverable continuation
    assert partial_file.read_text(encoding="utf-8") == "saved before hang\n"


def test_noisy_logical_infinite_loop_is_caught_by_repeat_detector(tmp_path: Path):
    """Negative: A noisy process stuck emitting identical error lines MUST be terminated early."""
    fl = _load_forge_loop()
    script = tmp_path / "noisy_loop.py"
    script.write_text(
        "import sys, time\n"
        "for _ in range(100):\n"
        "    print('{\"type\":\"error\",\"message\":\"stuck_loop\"}', flush=True)\n"
        "    time.sleep(0.1)\n",
        encoding="utf-8",
    )
    t0 = time.monotonic()
    rc, timed_out, _ = fl._run_harness_subprocess(
        [sys.executable, str(script)],
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_secs=20,
        stall_timeout_secs=0.0,
        repeat_stall_threshold=4,
        capture_stdout=True,
    )
    elapsed = time.monotonic() - t0
    assert timed_out is True
    assert rc == 124
    assert elapsed < 5.0


def test_alternating_two_cycle_loop_detection():
    tracker = liveness_ops.StructuredEventTracker(repeat_stall_threshold=3)
    for _ in range(2):
        tracker.feed_line('{"type":"tool","name":"read"}')
        tracker.feed_line('{"type":"error","message":"permission denied"}')
    assert tracker.loop_stalled is False
    tracker.feed_line('{"type":"tool","name":"read"}')
    tracker.feed_line('{"type":"error","message":"permission denied"}')
    assert tracker.loop_stalled is True


def test_unsupported_os_probe_fails_open_never_false_kills(tmp_path: Path, monkeypatch):
    """P1 regression: On platforms where OS process-tree probe is unsupported (e.g. Windows),
    evaluate() MUST fail open and never issue terminate_stall."""
    monkeypatch.setattr(
        liveness_ops,
        "probe_process_tree_activity",
        lambda pid: liveness_ops.ProcessTreeSample(False, True, 0, 0),
    )
    mon = liveness_ops.MultiSignalLivenessMonitor(
        pid=12345,
        cwd=tmp_path,
        wall_timeout_secs=30.0,
        stall_timeout_secs=1.0,
        probe_interval_secs=0.1,
        start_time=0.0,
    )
    dec = mon.evaluate(now=10.0)
    assert dec.action == "continue"
    assert dec.reason == "os_probe_unsupported_fail_open"
    # Hard wall-clock ceiling still protects against infinite hangs
    dec_wall = mon.evaluate(now=31.0)
    assert dec_wall.action == "terminate_wall_clock"


def test_production_env_wiring_in_run_harness_subprocess(tmp_path: Path):
    """P1 regression: _run_harness_subprocess automatically resolves FORGE_STALL_TIMEOUT from env."""
    fl = _load_forge_loop()
    script = tmp_path / "env_hang.py"
    script.write_text("import time; time.sleep(20)\n", encoding="utf-8")
    env = dict(os.environ)
    env["FORGE_STALL_TIMEOUT"] = "0.8"
    t0 = time.monotonic()
    rc, timed_out, _ = fl._run_harness_subprocess(
        [sys.executable, str(script)],
        cwd=tmp_path,
        env=env,
        timeout_secs=15,
    )
    assert timed_out is True
    assert rc == 124
    assert (time.monotonic() - t0) < 8.0


def test_p1_2_same_tool_name_with_different_arguments_completes_normally(tmp_path: Path):
    """W531-C3 / P1-2: Consecutive tool calls with the same tool name but different arguments must NOT be killed as a loop."""
    script = tmp_path / "normal_reads.py"
    script.write_text(
        "import json, time\n"
        "for path in ('README.md', 'app.txt', 'verify.py', 'config.json'):\n"
        "    print(json.dumps({'type': 'tool_call', 'name': 'read_file', 'arguments': {'path': path}}), flush=True)\n"
        "    time.sleep(0.05)\n"
        "print(json.dumps({'type': 'exit', 'status': 'ok'}), flush=True)\n",
        encoding="utf-8",
    )
    fl = _load_forge_loop()
    rc, timed_out, out = fl._run_harness_subprocess(
        [sys.executable, str(script)],
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_secs=10,
        capture_stdout=True,
        stall_timeout_secs=0,
        repeat_stall_threshold=3,
    )
    assert rc == 0, out
    assert timed_out is False
    assert "verify.py" in out


def test_p1_2_bare_tool_events_without_args_fail_open_and_identical_args_still_kill(tmp_path: Path):
    """W531-C3 / P1-2: Bare tool events without args never false-kill; identical tool+args repeats still terminate."""
    bare = tmp_path / "bare_tools.py"
    bare.write_text(
        "import json, time\n"
        "for _ in range(5):\n"
        "    print(json.dumps({'type': 'tool_call', 'name': 'read_file'}), flush=True)\n"
        "    time.sleep(0.02)\n",
        encoding="utf-8",
    )
    fl = _load_forge_loop()
    rc_bare, to_bare, _ = fl._run_harness_subprocess(
        [sys.executable, str(bare)],
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_secs=10,
        capture_stdout=True,
        stall_timeout_secs=0,
        repeat_stall_threshold=3,
    )
    assert rc_bare == 0
    assert to_bare is False

    dup = tmp_path / "dup_tools.py"
    dup.write_text(
        "import json, time\n"
        "for i in range(20):\n"
        "    print(json.dumps({'type': 'tool_call', 'id': f'call-{i}', 'name': 'read_file', 'arguments': {'path': 'same.py'}}), flush=True)\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    rc_dup, to_dup, _ = fl._run_harness_subprocess(
        [sys.executable, str(dup)],
        cwd=tmp_path,
        env=dict(os.environ),
        timeout_secs=10,
        capture_stdout=True,
        stall_timeout_secs=0,
        repeat_stall_threshold=3,
    )
    assert rc_dup == 124
    assert to_dup is True


def test_p1_2_recoverable_failure_preserves_native_session_and_home(tmp_path: Path):
    """W531-C3 / P1-2: First recoverable timeout preserves native_session_id and worker home; fatal or repeated failure resets."""
    home = tmp_path / "session_home"
    home.mkdir()
    (home / "memory.txt").write_text("state", encoding="utf-8")
    sess = {"native_session_id": "sid-abc"}

    # 1st recoverable timeout -> preserves session ID and home directory
    h1, r1, kept1, reason1 = liveness_ops.handle_session_on_harness_failure(
        sess,
        home,
        "implementer",
        harness="codex",
        harness_cmd="",
        rc=124,
        timed_out=True,
        captured_stdout="working...",
        native_sc_enabled=True,
        is_session_reuse=True,
    )
    assert kept1 is True
    assert reason1 == "recoverable_failure_preserved"
    assert sess["native_session_id"] == "sid-abc"
    assert h1 == home and home.is_dir() and (home / "memory.txt").is_file()
    assert r1 == "implementer"

    # 2nd consecutive failure -> unrecoverable, clears session ID and removes home
    h2, r2, kept2, reason2 = liveness_ops.handle_session_on_harness_failure(
        sess,
        home,
        "implementer",
        harness="codex",
        harness_cmd="",
        rc=124,
        timed_out=True,
        captured_stdout="stalled again",
        native_sc_enabled=True,
        is_session_reuse=True,
    )
    assert kept2 is False
    assert reason2 == "repeated_session_failure"
    assert "native_session_id" not in sess
    assert h2 is None and not home.exists()
    assert r2 == ""

    # Fatal session-not-found error resets immediately on 1st failure
    home2 = tmp_path / "session_home_2"
    home2.mkdir()
    sess2 = {"native_session_id": "sid-bad"}
    h3, r3, kept3, reason3 = liveness_ops.handle_session_on_harness_failure(
        sess2,
        home2,
        "implementer",
        harness="codex",
        harness_cmd="",
        rc=1,
        timed_out=False,
        captured_stdout="Error: session not found",
        native_sc_enabled=True,
        is_session_reuse=True,
    )
    assert kept3 is False
    assert reason3 == "fatal_session_error"
    assert "native_session_id" not in sess2
    assert h3 is None and not home2.exists()
