"""Shared loop helpers extracted from forge-loop.py (V6B1-C1).

Keeps runtime/scripts/forge-loop.py well under the 2,000-line architectural
ceiling while providing reusable git sync, stall fingerprinting, harness binary
discovery (including Windows Desktop OpenCode and dsh/deepseek-harness), and
JSON stdout capture utilities.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from . import config_policy, verify_signals

SUPPORTED_NATIVE_HARNESSES = ("codex", "claude", "opencode")
KNOWN_HARNESSES = ("codex", "claude", "opencode", "dsh", "custom")

_STDOUT_LOCK = threading.Lock()


def has_origin(repo_root: Path) -> bool:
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


def integration_branch(repo_root: Path) -> str:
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


def stall_state_path(repo_root: Path) -> Path:
    return repo_root / ".tmp" / "forge-loop-stall-state.json"


def load_stall_state(repo_root: Path) -> tuple[tuple[str, str, str, str, int] | None, int]:
    path = stall_state_path(repo_root)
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


def save_stall_state(
    repo_root: Path,
    fingerprint: tuple[str, str, str, str, int],
    consecutive_stalls: int,
) -> None:
    path = stall_state_path(repo_root)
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


def git_head_sha(repo_root: Path) -> str:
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


def compute_progress_fingerprint(
    repo_root: Path,
    project_action: str,
    task_id: str,
    decision: str,
    pending_inputs_count: int,
) -> tuple[str, str, str, str, int]:
    """Compute stall fingerprint from effective product state rather than bare administrative HEAD."""
    try:
        from . import auto_exec as _ae

        progress_token = str(_ae.compute_product_tree_digest(repo_root) or "")
    except Exception:
        progress_token = git_head_sha(repo_root)
    return (progress_token, project_action, task_id, decision, int(pending_inputs_count))


def sync_integration(repo_root: Path) -> bool:
    branch = integration_branch(repo_root)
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
    h1 = git_head_sha(repo_root)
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


def read_fencing_token(repo_root: Path) -> int:
    for rel in (".agents/coordination.json", ".agents/lock.json"):
        p = repo_root / rel
        if p.is_file():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                return int((d.get("fencing_token", 0) if isinstance(d, dict) else 0) or 0)
            except Exception:
                return 0
    return 0


def state_lock_file(repo_root: Path) -> str:
    return ".agents/coordination.json" if (repo_root / ".agents/coordination.json").is_file() else ".agents/lock.json"


def capture_json_call(fn: Any, *args: Any, **kwargs: Any) -> tuple[int, dict[str, Any], str]:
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


def discover_harness_binary(
    harness: str,
    *,
    which_fn: Callable[[str], str | None] | None = None,
    env: Mapping[str, str] | None = None,
    is_windows_fn: Callable[[], bool] | None = None,
) -> str | None:
    """Resolve an installed harness CLI binary across PATH and known desktop/user install paths.

    Supports ``codex``, ``claude``, ``opencode`` (including Windows Desktop / ~/.opencode / npm paths),
    and ``dsh`` (also probing ``deepseek-harness`` alias).
    """
    h = str(harness or "").strip().lower()
    if not h:
        return None
    eff_which = which_fn or shutil.which
    eff_env = os.environ if env is None else env
    eff_win = verify_signals.is_windows() if is_windows_fn is None else bool(is_windows_fn())

    candidates = [h]
    if h == "dsh":
        candidates.append("deepseek-harness")
    for name in candidates:
        found = eff_which(name)
        if found:
            return found

    home_raw = str(eff_env.get("HOME") or eff_env.get("USERPROFILE") or "").strip()
    home = Path(home_raw) if home_raw else Path.home()
    fallback_paths: list[Path] = []
    if h == "opencode":
        if eff_win:
            local_app = str(eff_env.get("LOCALAPPDATA") or "").strip()
            app_data = str(eff_env.get("APPDATA") or "").strip()
            if local_app:
                fallback_paths.extend([
                    Path(local_app) / "OpenCode" / "opencode.exe",
                    Path(local_app) / "Programs" / "OpenCode" / "opencode.exe",
                    Path(local_app) / "opencode" / "bin" / "opencode.exe",
                ])
            if app_data:
                fallback_paths.append(Path(app_data) / "npm" / "opencode.cmd")
            fallback_paths.append(home / ".opencode" / "bin" / "opencode.exe")
        else:
            fallback_paths.extend([
                home / ".opencode" / "bin" / "opencode",
                home / ".local" / "bin" / "opencode",
                home / ".bun" / "bin" / "opencode",
            ])
    elif h == "dsh":
        exe = ".exe" if eff_win else ""
        fallback_paths.extend([
            home / ".local" / "bin" / f"dsh{exe}",
            home / ".cargo" / "bin" / f"dsh{exe}",
            home / ".local" / "bin" / f"deepseek-harness{exe}",
        ])
    elif h in ("codex", "claude"):
        exe = ".cmd" if eff_win else ""
        fallback_paths.append(home / ".local" / "bin" / f"{h}{exe}")

    for p in fallback_paths:
        if p.is_file():
            return str(p)
    return None


def preflight_harness(
    harness: str,
    harness_cmd: str,
    *,
    adapter: str = "",
    which_fn: Callable[[str], str | None] | None = None,
) -> tuple[bool, str]:
    """Validate harness availability BEFORE claiming any lease (U6M7-C2 / V6B1-C1)."""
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
    if h in SUPPORTED_NATIVE_HARNESSES and not cmd and discover_harness_binary(h, which_fn=which_fn) is None:
        py_cmd = verify_signals.default_python_cmd()
        return False, (
            f"Harness CLI '{h}' not found in PATH or known user install locations. "
            f"Install '{h}' (or another native CLI: {'/'.join(SUPPORTED_NATIVE_HARNESSES)}), "
            f"set FORGE_HARNESS_CMD, or use host-session Driver mode (`{py_cmd} .agents/scripts/proto.py driver-begin --owner <SLOT_ID> --json` + `driver-settle --json`)."
        )
    return True, ""


def record_loop_slice_telemetry(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    harness: str,
    elapsed_ms: int,
    settle_status: str,
    role: str = "worker",
    session_kind: str = "child",
    model: str = "",
    provider: str = "",
    failure_type: str = "NONE",
    raw_harness_output: str = "",
) -> dict[str, Any]:
    """Emit automatic session telemetry for a loop slice without bloating forge-loop.py."""
    from . import session_telemetry
    return session_telemetry.record_session_telemetry(
        repo_root,
        goal_id=goal_id,
        task_id=task_id,
        harness=harness,
        elapsed_ms=elapsed_ms,
        settle_status=settle_status,
        role=role,
        session_kind=session_kind,
        model=model,
        provider=provider,
        failure_type=failure_type,
        raw_harness_output=raw_harness_output,
    )
