#!/usr/bin/env python3
"""Deterministic verification signal scanning, glob matching, and receipt validation (stdlib-only)."""

from __future__ import annotations

# contract: V518-C2
import ctypes
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

try:
    from . import config_policy
except ImportError:  # pragma: no cover
    _cp_spec = importlib.util.spec_from_file_location(
        "forge_lib_config_policy",
        Path(__file__).resolve().with_name("config_policy.py"),
    )
    if _cp_spec is None or _cp_spec.loader is None:
        raise
    config_policy = importlib.util.module_from_spec(_cp_spec)
    _cp_spec.loader.exec_module(config_policy)

# Full CSI ANSI escape sequence pattern (colors, cursor movement, line erase, etc.)
ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

# Microsoft Store Python execution alias placeholder pattern (WindowsApps\python*.exe)
_WINDOWS_STORE_PY_RE = re.compile(
    r"(?:^|[/\\])windowsapps[/\\]python(?:\d+(?:\.\d+)*)?\.exe$",
    re.IGNORECASE,
)


def is_windows() -> bool:
    """Return True when running on native Windows."""
    return os.name == "nt"


def normalize_rel_path(path: str | Path) -> str:
    """Normalize a relative path to POSIX forward slashes without a leading './'."""
    text = str(path or "").replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    return text


def is_windows_store_python_stub(path: str | Path | None) -> bool:
    """Detect Microsoft Store execution alias placeholder executables under WindowsApps."""
    if not path:
        return False
    return bool(_WINDOWS_STORE_PY_RE.search(str(path).strip()))


def resolve_python_executable(
    env: Mapping[str, str] | None = None,
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    is_windows_fn: Callable[[], bool] | None = None,
    executable_override: str | None = None,
) -> str:
    """Resolve a usable Python executable, honoring FORGE_PYTHON and skipping Windows Store stubs."""
    eff_win = is_windows() if is_windows_fn is None else bool(is_windows_fn())
    eff_env = os.environ if env is None else env
    override = str(eff_env.get("FORGE_PYTHON") or "").strip()
    if override:
        return override

    current = str(executable_override if executable_override is not None else (sys.executable or "")).strip()
    if current and not (eff_win and is_windows_store_python_stub(current)):
        return current

    candidates = ("python", "python3", "py") if eff_win else ("python3", "python")
    for name in candidates:
        found = which_fn(name)
        if not found:
            continue
        if eff_win and is_windows_store_python_stub(found):
            continue
        return found

    if current:
        return current
    return "python" if eff_win else "python3"


def _quote_python_cmd(exe: str, *, is_windows_flag: bool) -> str:
    """Quote a Python executable path when it contains whitespace or shell metacharacters."""
    token = str(exe or "").strip()
    if not token:
        return "python" if is_windows_flag else "python3"
    if is_windows_flag:
        if token.startswith('"') and token.endswith('"') and len(token) >= 2:
            return token
        if any(ch.isspace() for ch in token):
            return f'"{token}"'
        return token
    return shlex.quote(token)


def default_python_cmd(
    env: Mapping[str, str] | None = None,
    *,
    is_windows_fn: Callable[[], bool] | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> str:
    """Return the Python command token for generated CLI hints and default verify_cmd strings.

    Honors FORGE_PYTHON when set, resolves a Windows Store-stub-safe interpreter on
    Windows, quotes paths containing whitespace/metacharacters, and keeps 'python3'
    on POSIX for backward-compatible generated commands.
    """
    eff_win = is_windows() if is_windows_fn is None else bool(is_windows_fn())
    eff_env = os.environ if env is None else env
    override = str(eff_env.get("FORGE_PYTHON") or "").strip()
    if override:
        return _quote_python_cmd(override, is_windows_flag=eff_win)
    if eff_win:
        resolved = resolve_python_executable(
            env=eff_env,
            which_fn=which_fn,
            is_windows_fn=is_windows_fn,
        )
        return _quote_python_cmd(resolved, is_windows_flag=True)
    return "python3"


def build_shell_argv(
    cmd: str,
    *,
    is_windows_fn: Callable[[], bool] | None = None,
    env: Mapping[str, str] | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    """Build a cross-platform shell argv list without hardcoding POSIX ['sh', '-c', ...]."""
    eff_win = is_windows() if is_windows_fn is None else bool(is_windows_fn())
    if eff_win:
        eff_env = os.environ if env is None else env
        comspec = str(eff_env.get("COMSPEC") or "").strip() or "cmd.exe"
        return [comspec, "/d", "/c", cmd]
    shell_bin = which_fn("sh") or "sh"
    return [shell_bin, "-c", cmd]


def terminate_process_tree(
    proc: subprocess.Popen[Any],
    grace_secs: float = 5.0,
    *,
    is_windows_fn: Callable[[], bool] | None = None,
    run_fn: Callable[..., Any] | None = None,
) -> None:
    """Terminate a process and its descendants cleanly on both Windows and POSIX."""
    if proc.poll() is not None:
        return
    eff_win = is_windows() if is_windows_fn is None else bool(is_windows_fn())
    if eff_win:
        runner = run_fn or subprocess.run
        try:
            runner(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=max(2.0, float(grace_secs)),
            )
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=2.0)
        except Exception:
            pass
        return

    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = -1
    try:
        if pgid > 0:
            os.killpg(pgid, signal.SIGTERM)
        else:
            proc.terminate()
    except OSError:
        pass
    deadline = time.monotonic() + max(0.2, float(grace_secs))
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.05)
    try:
        if pgid > 0:
            os.killpg(pgid, signal.SIGKILL)
        else:
            proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=2.0)
    except Exception:
        pass


def run_shell_command(
    cmd: str,
    *,
    cwd: Path | str,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
    capture_output: bool = True,
    is_windows_fn: Callable[[], bool] | None = None,
    grace_secs: float = 2.0,
) -> subprocess.CompletedProcess[str]:
    """Execute a shell command cross-platform with UTF-8 decoding and process-tree timeout cleanup."""
    eff_win = is_windows() if is_windows_fn is None else bool(is_windows_fn())
    child_env = dict(os.environ if env is None else env)
    child_env.setdefault("PYTHONIOENCODING", "utf-8")
    popen_kwargs: dict[str, Any] = {
        "cwd": cwd,
        "env": child_env,
        "stdout": subprocess.PIPE if capture_output else None,
        "stderr": subprocess.PIPE if capture_output else None,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    popen_args: str | list[str]
    if eff_win:
        popen_args = cmd
        popen_kwargs["shell"] = True
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    else:
        popen_args = build_shell_argv(cmd, is_windows_fn=is_windows_fn, env=child_env)
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(popen_args, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        terminate_process_tree(proc, grace_secs=grace_secs, is_windows_fn=is_windows_fn)
        try:
            stdout, stderr = proc.communicate(timeout=2.0)
        except Exception:
            stdout, stderr = "", ""
        raise subprocess.TimeoutExpired(popen_args, timeout, output=stdout, stderr=stderr)
    return subprocess.CompletedProcess(
        args=popen_args,
        returncode=int(proc.returncode if proc.returncode is not None else 1),
        stdout=stdout or "",
        stderr=stderr or "",
    )


def is_pid_running(pid: int, *, is_windows_fn: Callable[[], bool] | None = None) -> bool:
    """Check whether a process ID is alive cross-platform without POSIX-only os.kill assumptions."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    eff_win = is_windows() if is_windows_fn is None else bool(is_windows_fn())
    if eff_win:
        process_query_limited = 0x1000
        still_active = 259
        error_access_denied = 5
        try:
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(process_query_limited, False, int(pid))
            if not handle:
                return int(kernel32.GetLastError()) == error_access_denied
            try:
                exit_code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return int(exit_code.value) == still_active
            finally:
                kernel32.CloseHandle(handle)
        except (OSError, AttributeError, ValueError):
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


def link_or_copy(
    src: Path,
    dst: Path,
    *,
    symlink_fn: Callable[[Path, Path], None] | None = None,
) -> str:
    """Create a symlink at dst pointing to src, falling back to copy when symlinks are disallowed."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink() or dst.is_file():
        dst.unlink()
    elif dst.is_dir():
        shutil.rmtree(dst)
    try:
        if symlink_fn is not None:
            symlink_fn(src, dst)
        else:
            os.symlink(src, dst)
        return "symlink"
    except (OSError, NotImplementedError):
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        return "copy"


DEFAULT_VERIFY_WARNING_PATTERNS: tuple[str, ...] = (
    r"(?i)^\s*WARN(?:ING)?[:\s\[]",
    r"^\s*\(!\)\s+",
    r"(?i)is dynamically imported by .* but also statically imported by",
    r"(?i)Some chunks are larger than",
    r"(?i)DeprecationWarning:",
)

DEFAULT_FAIL_ON_WARNING_PATTERNS: tuple[str, ...] = ()

DEFAULT_HIGH_BLAST_RADIUS_GLOBS: tuple[str, ...] = (
    "**/pyproject.toml",
    "**/package.json",
    "**/Cargo.toml",
    "**/go.mod",
    "**/Dockerfile*",
    "**/docker-compose*.yml",
    "**/docker-compose*.yaml",
    "**/vite.config.*",
    "**/webpack.config.*",
    "**/rollup.config.*",
    "**/next.config.*",
    "**/nuxt.config.*",
    "**/router.*",
    ".github/workflows/**",
)

DEFAULT_INVARIANT_TIMEOUT_SECONDS: int = 300


def strip_ansi_and_cr(text: str) -> str:
    """Strip full CSI ANSI control sequences and carriage returns."""
    if not text:
        return ""
    return ANSI_CSI_RE.sub("", text).replace("\r", "")


def _normalize_str_list(val: Any, default: tuple[str, ...] = ()) -> list[str]:
    if isinstance(val, (list, tuple)):
        return [str(x) for x in val if isinstance(x, str) and x.strip()]
    return list(default)


def _load_config_at_ref(repo_root: Path, ref: str | None = None) -> dict[str, Any]:
    """Load config from working tree (ref=None/'WORKTREE') or from git show <ref>:.agents/config.json."""
    if ref is None or not str(ref).strip() or str(ref).strip().upper() == "WORKTREE":
        return config_policy.load_config(repo_root)
    rref = str(ref).strip()
    proc = subprocess.run(
        ["git", "show", f"{rref}:.agents/config.json"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return config_policy.build_default_config()
    try:
        loaded = json.loads(proc.stdout.decode("utf-8", errors="replace"))
    except ValueError:
        return config_policy.build_default_config()
    if not isinstance(loaded, dict):
        return config_policy.build_default_config()
    base = config_policy.build_default_config()
    loaded_proto = loaded.get("protocol")
    if isinstance(loaded_proto, dict):
        base["protocol"].update(loaded_proto)
    return base


def get_signal_config(repo_root: Path, *, ref: str | None = None) -> dict[str, Any]:
    """Load protocol verification-signal and invariant settings from repo config (worktree or historical ref)."""
    cfg = _load_config_at_ref(repo_root, ref=ref)
    proto = cfg.get("protocol") if isinstance(cfg.get("protocol"), dict) else {}

    if "verify_warning_patterns" in proto and isinstance(proto.get("verify_warning_patterns"), list):
        warning_patterns = _normalize_str_list(proto.get("verify_warning_patterns"))
    else:
        warning_patterns = list(DEFAULT_VERIFY_WARNING_PATTERNS)

    fail_on_patterns = _normalize_str_list(proto.get("fail_on_warning_patterns"), DEFAULT_FAIL_ON_WARNING_PATTERNS)

    if "high_blast_radius_globs" in proto and isinstance(proto.get("high_blast_radius_globs"), list):
        blast_globs = _normalize_str_list(proto.get("high_blast_radius_globs"))
    else:
        blast_globs = list(DEFAULT_HIGH_BLAST_RADIUS_GLOBS)

    invariant_cmds = _normalize_str_list(proto.get("invariant_cmds"))

    raw_timeout = proto.get("invariant_timeout_seconds", DEFAULT_INVARIANT_TIMEOUT_SECONDS)
    try:
        timeout_sec = int(raw_timeout)
        if timeout_sec <= 0:
            timeout_sec = DEFAULT_INVARIANT_TIMEOUT_SECONDS
    except (TypeError, ValueError):
        timeout_sec = DEFAULT_INVARIANT_TIMEOUT_SECONDS

    return {
        "verify_warning_patterns": warning_patterns,
        "fail_on_warning_patterns": fail_on_patterns,
        "high_blast_radius_globs": blast_globs,
        "invariant_cmds": invariant_cmds,
        "invariant_timeout_seconds": timeout_sec,
    }


def compute_warning_config_sha256(
    warning_patterns: list[str],
    fail_on_patterns: list[str],
) -> str:
    """Compute a deterministic SHA-256 digest of warning scanning configuration."""
    payload = {
        "verify_warning_patterns": list(warning_patterns),
        "fail_on_warning_patterns": list(fail_on_patterns),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_invariant_config_sha256(
    invariant_cmds: list[str],
    high_blast_radius_globs: list[str],
    invariant_timeout_seconds: int = DEFAULT_INVARIANT_TIMEOUT_SECONDS,
) -> str:
    """Compute a deterministic SHA-256 digest of invariant execution configuration."""
    payload = {
        "invariant_cmds": list(invariant_cmds),
        "high_blast_radius_globs": list(high_blast_radius_globs),
        "invariant_timeout_seconds": int(invariant_timeout_seconds),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def find_invalid_regex_patterns(patterns: list[str]) -> list[str]:
    """Return error descriptions for any invalid regular expressions in patterns."""
    bad: list[str] = []
    for pat in patterns:
        if not isinstance(pat, str) or not pat:
            continue
        try:
            re.compile(pat)
        except re.error as exc:
            bad.append(f"{pat!r}: {exc}")
    return bad


def _compile_patterns(patterns: list[str]) -> list[re.Pattern[str]]:
    compiled: list[re.Pattern[str]] = []
    for pat in patterns:
        if not isinstance(pat, str) or not pat:
            continue
        try:
            compiled.append(re.compile(pat))
        except re.error:
            continue
    return compiled


def scan_warnings(
    stdout: str,
    stderr: str,
    warning_patterns: list[str],
    fail_on_patterns: list[str],
    *,
    max_lines: int = 10,
    max_line_len: int = 200,
) -> dict[str, Any]:
    """Scan ANSI/CR-cleaned stdout & stderr for warning patterns and fail-on-warning triggers."""
    invalid_fail = find_invalid_regex_patterns(fail_on_patterns)
    warn_res = _compile_patterns(warning_patterns)
    fail_res = _compile_patterns(fail_on_patterns)

    warnings_detected: list[str] = []
    seen_warnings: set[str] = set()
    warnings_count = 0
    warning_gate_failed = bool(invalid_fail)

    cleaned_chunks = []
    if stdout:
        cleaned_chunks.append(strip_ansi_and_cr(stdout))
    if stderr:
        cleaned_chunks.append(strip_ansi_and_cr(stderr))

    for chunk in cleaned_chunks:
        for line in chunk.splitlines():
            if not line.strip():
                continue
            matched_fail = any(rx.search(line) for rx in fail_res)
            matched_warn = matched_fail or any(rx.search(line) for rx in warn_res)
            if matched_fail:
                warning_gate_failed = True
            if matched_warn:
                warnings_count += 1
                norm_line = line.strip()[:max_line_len]
                if norm_line not in seen_warnings:
                    seen_warnings.add(norm_line)
                    if len(warnings_detected) < max_lines:
                        warnings_detected.append(norm_line)

    out: dict[str, Any] = {
        "warnings_detected": warnings_detected,
        "warnings_count": warnings_count,
        "warning_gate_failed": warning_gate_failed,
        "warning_config_sha256": compute_warning_config_sha256(warning_patterns, fail_on_patterns),
    }
    if invalid_fail:
        out["invalid_fail_on_patterns"] = invalid_fail
    return out


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a POSIX glob supporting zero-or-more leading **/, internal /**/, and trailing /**."""
    pat = pattern.replace("\\", "/").strip()
    if pat.startswith("./"):
        pat = pat[2:]
    i = 0
    n = len(pat)
    out: list[str] = ["^"]
    while i < n:
        if pat[i : i + 3] == "**/":
            out.append("(?:.*/)?")
            i += 3
        elif pat[i : i + 3] == "/**" and i + 3 == n:
            out.append("/.*")
            i += 3
        elif pat[i : i + 2] == "**":
            out.append(".*")
            i += 2
        elif pat[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pat[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def match_path_glob(path_str: str, pattern: str) -> bool:
    """Match a repo-relative POSIX path against a glob pattern."""
    norm_path = str(path_str or "").replace("\\", "/").strip()
    if norm_path.startswith("./"):
        norm_path = norm_path[2:]
    if not norm_path or not pattern:
        return False
    return bool(_glob_to_regex(pattern).match(norm_path))


def filter_blast_radius_paths(paths: list[str], globs: list[str]) -> list[str]:
    """Return sorted unique paths matching any high-blast-radius glob."""
    if not paths or not globs:
        return []
    compiled = [_glob_to_regex(g) for g in globs if isinstance(g, str) and g.strip()]
    hits: set[str] = set()
    for raw in paths:
        norm = str(raw or "").replace("\\", "/").strip()
        if norm.startswith("./"):
            norm = norm[2:]
        if not norm:
            continue
        if any(rx.match(norm) for rx in compiled):
            hits.add(norm)
    return sorted(hits)


def check_invariant_results_complete(
    invariant_cmds: list[str],
    invariant_results: Any,
    task_id: str,
    repo_root: Path | None = None,
) -> list[str]:
    """Verify every required invariant_cmd is present in invariant_results and exited 0."""
    tid = str(task_id or "").strip()
    if not isinstance(invariant_results, list):
        return [f"verify-proof: missing or invalid invariant_results list in verify-{tid}.json"]
    hint_root = Path(repo_root) if repo_root is not None else Path.cwd()
    proto_cmd = config_policy.resolve_runtime_command(hint_root, "proto", default_python_cmd())

    by_cmd: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for entry in invariant_results:
        if not isinstance(entry, dict):
            errors.append(f"verify-proof: malformed invariant_results entry in verify-{tid}.json")
            continue
        c = str(entry.get("cmd") or "").strip()
        if c:
            by_cmd[c] = entry
        if type(entry.get("exit_code")) is not int or entry.get("exit_code") != 0 or entry.get("error"):
            errors.append(
                f"verify-proof: invariant_cmd failed in verify-{tid}.json "
                f"(cmd={c!r}, exit_code={entry.get('exit_code')}, error={entry.get('error')!r})"
            )

    for req_cmd in invariant_cmds:
        rc = str(req_cmd or "").strip()
        if not rc:
            continue
        if rc not in by_cmd:
            errors.append(
                f"verify-proof: missing required invariant_cmd result {rc!r} in verify-{tid}.json "
                f"(re-run `{proto_cmd} run-verify --task-id {tid}`)"
            )
    return errors


def _git_diff_names_between(repo_root: Path, base_ref: str, target_ref: str) -> list[str]:
    """Return paths changed between base_ref and target_ref, or [] if refs are invalid."""
    b = str(base_ref or "").strip()
    t = str(target_ref or "").strip()
    if not b or not t:
        return []
    for candidate in (b, t):
        chk = subprocess.run(
            ["git", "rev-parse", "--verify", f"{candidate}^{{commit}}"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if chk.returncode != 0:
            return []
    df = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", b, t, "--"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if df.returncode != 0 or not df.stdout:
        return []
    out: list[str] = []
    for raw in df.stdout.split(b"\0"):
        if raw:
            p = raw.decode("utf-8", errors="replace").replace("\\", "/").strip()
            if p:
                out.append(p)
    return out


def _git_commit_touched_paths(repo_root: Path, commit_ref: str, *, include_root: bool = False) -> list[str]:
    """Return paths modified by a single git commit."""
    cref = str(commit_ref or "").strip()
    if not cref:
        return []
    chk = subprocess.run(
        ["git", "rev-parse", "--verify", f"{cref}^{{commit}}"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if chk.returncode != 0:
        return []
    if not include_root:
        parent = subprocess.run(
            ["git", "rev-parse", "--verify", f"{cref}^"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if parent.returncode != 0:
            return []
    cmd = ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", "-z"]
    if include_root:
        cmd.append("--root")
    cmd.append(cref)
    proc = subprocess.run(cmd, cwd=repo_root, capture_output=True, check=False)
    if proc.returncode != 0 or not proc.stdout:
        return []
    out: list[str] = []
    for raw in proc.stdout.split(b"\0"):
        if raw:
            p = raw.decode("utf-8", errors="replace").replace("\\", "/").strip()
            if p:
                out.append(p)
    return out


def _read_lock_base_sha(repo_root: Path, task_id: str, *, ref: str | None = None) -> str:
    """Read trusted lock base_sha for task_id from coordination.json or legacy lock.json."""
    tid = str(task_id or "").strip()
    if not tid:
        return ""
    candidates = (".agents/coordination.json", ".agents/lock.json")
    for rel in candidates:
        raw_text = ""
        if ref is not None and str(ref).strip() and str(ref).strip().upper() != "WORKTREE":
            proc = subprocess.run(
                ["git", "show", f"{str(ref).strip()}:{rel}"],
                cwd=repo_root,
                capture_output=True,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout:
                continue
            raw_text = proc.stdout.decode("utf-8", errors="replace")
        else:
            p = repo_root / rel
            if not p.is_file() or p.is_symlink():
                continue
            try:
                raw_text = p.read_text(encoding="utf-8")
            except OSError:
                continue
        try:
            data = json.loads(raw_text)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        lock_obj = data.get("lock") if isinstance(data.get("lock"), dict) else data
        if not isinstance(lock_obj, dict):
            continue
        if str(lock_obj.get("task_id") or "").strip() != tid:
            continue
        base_sha = str(lock_obj.get("base_sha") or "").strip()
        if base_sha:
            return base_sha
    return ""


def recompute_blast_radius_hits(
    repo_root: Path,
    *,
    task_id: str,
    globs: list[str],
    ref: str | None = None,
    base_ref: str | None = None,
    goal_rel: str | None = None,
    receipt_head_sha: str | None = None,
) -> list[str]:
    """Independently recompute blast-radius hits from trusted git/worktree evidence (never trusting receipt fields)."""
    if not globs:
        return []
    tid = str(task_id or "").strip()
    is_historical = ref is not None and bool(str(ref).strip()) and str(ref).strip().upper() != "WORKTREE"
    paths: set[str] = set()

    if is_historical:
        rref = str(ref).strip()
        if base_ref:
            paths.update(_git_diff_names_between(repo_root, str(base_ref).strip(), rref))
        paths.update(_git_commit_touched_paths(repo_root, rref, include_root=True))
        for lock_ref in (rref, f"{rref}^"):
            lock_base = _read_lock_base_sha(repo_root, tid, ref=lock_ref)
            if lock_base:
                paths.update(_git_diff_names_between(repo_root, lock_base, rref))
    else:
        eff_base = str(base_ref or "").strip() or _read_lock_base_sha(repo_root, tid, ref=None)
        paths.update(collect_changed_paths_for_verify(repo_root, lock_base_sha=eff_base))
        if goal_rel:
            goal_dir = repo_root / str(goal_rel).rstrip("/")
            if goal_dir.is_dir() and not goal_dir.is_symlink():
                paths.update(resolve_task_blast_radius_files(repo_root, goal_dir, tid, globs))
        if not paths and receipt_head_sha:
            paths.update(_git_commit_touched_paths(repo_root, str(receipt_head_sha).strip(), include_root=False))

    return filter_blast_radius_paths(sorted(paths), globs)


def validate_receipt_signals(
    repo_root: Path,
    receipt: dict[str, Any],
    task_id: str,
    *,
    ref: str | None = None,
    base_ref: str | None = None,
    goal_rel: str | None = None,
) -> list[str]:
    """Validate warning_gate_failed, warning_config_sha256, invalid regexes, independent blast-radius recomputation, and invariant_results completeness.

    When ref is a historical git commit, config and blast-radius diffs are read from git.
    100% backward-compatible with legacy receipts when fail_on_warning_patterns and
    invariant_cmds are both empty.
    """
    errors: list[str] = []
    tid = str(task_id or "").strip()

    if receipt.get("warning_gate_failed") is True:
        errors.append(
            f"verify-proof: warning_gate_failed=true in verify-{tid}.json "
            f"(fail_on_warning_patterns triggered)"
        )

    sig_cfg = get_signal_config(repo_root, ref=ref)
    fail_on_patterns = sig_cfg["fail_on_warning_patterns"]
    warning_patterns = sig_cfg["verify_warning_patterns"]
    invariant_cmds = sig_cfg["invariant_cmds"]
    blast_globs = sig_cfg["high_blast_radius_globs"]
    timeout_sec = sig_cfg["invariant_timeout_seconds"]

    if fail_on_patterns:
        bad_regexes = find_invalid_regex_patterns(fail_on_patterns)
        for bad in bad_regexes:
            errors.append(
                f"verify-proof: invalid regex in protocol.fail_on_warning_patterns ({bad})"
            )
        expected_w_sha = compute_warning_config_sha256(warning_patterns, fail_on_patterns)
        recorded_w_sha = str(receipt.get("warning_config_sha256") or "").strip()
        if not recorded_w_sha or recorded_w_sha != expected_w_sha:
            errors.append(
                f"verify-proof: stale or missing warning_config_sha256 in verify-{tid}.json "
                f"(recorded={recorded_w_sha[:12] or 'missing'} != expected={expected_w_sha[:12]}; "
                f"re-run `{config_policy.resolve_runtime_command(repo_root, 'proto', default_python_cmd())} run-verify --task-id {tid}`)"
            )

    if invariant_cmds:
        expected_i_sha = compute_invariant_config_sha256(invariant_cmds, blast_globs, timeout_sec)
        recorded_i_sha = str(receipt.get("invariant_config_sha256") or "").strip()
        if not recorded_i_sha or recorded_i_sha != expected_i_sha:
            errors.append(
                f"verify-proof: stale or missing invariant_config_sha256 in verify-{tid}.json "
                f"(recorded={recorded_i_sha[:12] or 'missing'} != expected={expected_i_sha[:12]}; "
                f"re-run `{config_policy.resolve_runtime_command(repo_root, 'proto', default_python_cmd())} run-verify --task-id {tid}`)"
            )
        inv_results = receipt.get("invariant_results")
        if not isinstance(inv_results, list):
            errors.append(f"verify-proof: missing invariant_results list in verify-{tid}.json")
        blast_hits = receipt.get("blast_radius_hits")
        if not isinstance(blast_hits, list):
            errors.append(f"verify-proof: missing blast_radius_hits list in verify-{tid}.json")
            blast_hits = []
        recorded_hits = [str(p).strip() for p in blast_hits if isinstance(p, str) and p.strip()]
        expected_hits = recompute_blast_radius_hits(
            repo_root,
            task_id=tid,
            globs=blast_globs,
            ref=ref,
            base_ref=base_ref,
            goal_rel=goal_rel,
            receipt_head_sha=str(receipt.get("head_sha") or "").strip() or None,
        )
        missing_hits = sorted(set(expected_hits) - set(recorded_hits))
        if missing_hits:
            errors.append(
                f"verify-proof: tampered or incomplete blast_radius_hits in verify-{tid}.json "
                f"(missing independently computed hits: {', '.join(missing_hits)}; "
                f"re-run `{config_policy.resolve_runtime_command(repo_root, 'proto', default_python_cmd())} run-verify --task-id {tid}`)"
            )
        triggered = (tid in {"T998", "T999"}) or bool(recorded_hits) or bool(expected_hits)
        if triggered:
            errors.extend(check_invariant_results_complete(invariant_cmds, inv_results, tid, repo_root=repo_root))
        elif isinstance(inv_results, list):
            for entry in inv_results:
                if isinstance(entry, dict) and entry.get("exit_code") not in (0, None):
                    cmd_str = str(entry.get("cmd") or "").strip()
                    errors.append(
                        f"verify-proof: invariant_cmd failed in verify-{tid}.json "
                        f"(cmd={cmd_str!r}, exit_code={entry.get('exit_code')})"
                    )

    return errors


def validate_receipt_binding_legacy(
    repo_root: Path,
    receipt: dict[str, Any],
    *,
    task_id: str,
    task_obj: dict[str, Any] | None,
    goal_id: str = "",
    verify_cmd: str = "",
    ref: str | None = None,
    check_digest: bool = True,
    allow_descendant_candidate: bool = False,
) -> list[str]:
    """Validate complete W531 verification binding for legacy auto_exec receipts."""
    try:
        from . import verify_binding as _vb
    except ImportError:  # pragma: no cover
        import importlib.util as _iu

        _p = Path(__file__).resolve().with_name("verify_binding.py")
        _spec = _iu.spec_from_file_location("forge_lib_verify_binding", _p)
        if _spec is None or _spec.loader is None:
            return []
        _vb = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(_vb)
    env_fp = str(receipt.get("env_fingerprint") or "")
    ref_clean = str(ref or "") if ref and str(ref).upper() != "WORKTREE" else ""
    return _vb.validate_receipt_binding(
        repo_root,
        receipt,
        goal_id=str(goal_id or "").strip(),
        task_id=str(task_id or "").strip(),
        task_obj=task_obj,
        verify_cmd=str(verify_cmd or "").strip(),
        env_fingerprint=env_fp,
        candidate_ref=ref_clean,
        ref=ref_clean,
        check_digest=check_digest,
        allow_descendant_candidate=allow_descendant_candidate,
    )


def _extract_receipt_warnings(data: dict[str, Any]) -> list[str]:
    """Extract deduplicated warnings from top-level warnings_detected and invariant_results[].warnings_detected."""
    out: list[str] = []
    seen: set[str] = set()
    raw = data.get("warnings_detected")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                cleaned = item.strip()
                if cleaned and cleaned not in seen:
                    seen.add(cleaned)
                    out.append(cleaned)
    inv_results = data.get("invariant_results")
    if isinstance(inv_results, list):
        for entry in inv_results:
            if not isinstance(entry, dict):
                continue
            inv_warns = entry.get("warnings_detected")
            if not isinstance(inv_warns, list):
                continue
            for item in inv_warns:
                if isinstance(item, str):
                    cleaned = item.strip()
                    if cleaned and cleaned not in seen:
                        seen.add(cleaned)
                        out.append(cleaned)
    return out


def load_task_verify_warnings(repo_root: Path, goal_rel: str, task_id: str) -> list[str]:
    """Load non-empty warnings_detected (top-level + invariant_results) from a task's verify receipt."""
    tid = str(task_id or "").strip()
    if not tid or not goal_rel:
        return []
    receipt_path = repo_root / goal_rel / "evidence" / f"verify-{tid}.json"
    if not receipt_path.is_file() or receipt_path.is_symlink():
        return []
    try:
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    return _extract_receipt_warnings(data)


def load_goal_verify_warnings(
    repo_root: Path,
    goal_dir: Path,
    *,
    max_lines: int = 10,
) -> list[str]:
    """Aggregate deduplicated warnings (top-level + invariant_results) across prior-task verify receipts with source task IDs."""
    ev_dir = goal_dir / "evidence"
    if not ev_dir.is_dir() or ev_dir.is_symlink():
        return []
    aggregated: list[str] = []
    seen: set[str] = set()
    for path in sorted(ev_dir.glob("verify-*.json")):
        if not path.is_file() or path.is_symlink():
            continue
        tid = path.stem[len("verify-"):].strip()
        if not tid or tid in {"T998", "T999"}:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        for cleaned in _extract_receipt_warnings(data):
            if cleaned in seen:
                continue
            seen.add(cleaned)
            aggregated.append(f"[{tid}] {cleaned}")
            if len(aggregated) >= max_lines:
                return aggregated
    return aggregated


def format_verify_warnings_line(warnings: list[str], *, max_show: int = 3) -> str:
    """Format a compact factual line for worker prompts; returns '' when empty."""
    cleaned = [str(w).strip() for w in warnings if isinstance(w, str) and w.strip()]
    if not cleaned:
        return ""
    shown = "; ".join(cleaned[:max_show])
    extra = len(cleaned) - max_show
    suffix = f" (+{extra} more)" if extra > 0 else ""
    return f"- Verify warnings observed ({len(cleaned)}): {shown}{suffix}"


def collect_changed_paths_for_verify(repo_root: Path, lock_base_sha: str = "") -> list[str]:
    """Return union of staged/unstaged/untracked paths and lock_base_sha..HEAD diff paths."""
    paths: set[str] = set()

    st = subprocess.run(
        ["git", "status", "--porcelain", "-uall", "-z"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if st.returncode == 0 and st.stdout:
        tokens = st.stdout.split(b"\0")
        i = 0
        while i < len(tokens):
            entry = tokens[i]
            if len(entry) >= 4:
                status_xy = entry[:2].decode("utf-8", errors="replace")
                path_bytes = entry[3:]
                p1 = path_bytes.decode("utf-8", errors="replace").replace("\\", "/").strip()
                if p1:
                    paths.add(p1)
                if "R" in status_xy or "C" in status_xy:
                    i += 1
                    if i < len(tokens) and tokens[i]:
                        p2 = tokens[i].decode("utf-8", errors="replace").replace("\\", "/").strip()
                        if p2:
                            paths.add(p2)
            i += 1

    base = str(lock_base_sha or "").strip()
    if base:
        chk = subprocess.run(
            ["git", "rev-parse", "--verify", f"{base}^{{commit}}"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if chk.returncode == 0:
            df = subprocess.run(
                ["git", "diff", "--name-only", "--no-renames", "-z", base, "HEAD", "--"],
                cwd=repo_root,
                capture_output=True,
                check=False,
            )
            if df.returncode == 0 and df.stdout:
                for raw in df.stdout.split(b"\0"):
                    if raw:
                        p = raw.decode("utf-8", errors="replace").replace("\\", "/").strip()
                        if p:
                            paths.add(p)

    return sorted(paths)


def run_invariant_cmds(
    repo_root: Path,
    invariant_cmds: list[str],
    warning_patterns: list[str],
    fail_on_patterns: list[str],
    *,
    timeout_seconds: int = DEFAULT_INVARIANT_TIMEOUT_SECONDS,
    env: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Execute host-declared invariant_cmds with timeout and missing-binary handling."""
    results: list[dict[str, Any]] = []
    any_failed = False
    eff_timeout = max(1, int(timeout_seconds or DEFAULT_INVARIANT_TIMEOUT_SECONDS))

    for cmd in invariant_cmds:
        cmd_str = str(cmd or "").strip()
        if not cmd_str:
            continue
        try:
            proc = run_shell_command(
                cmd_str,
                cwd=repo_root,
                env=env,
                timeout=eff_timeout,
                capture_output=True,
            )
        except subprocess.TimeoutExpired:
            results.append(
                {
                    "cmd": cmd_str,
                    "exit_code": 124,
                    "warnings_detected": [],
                    "error": "timeout",
                }
            )
            any_failed = True
            continue
        except OSError as exc:
            results.append(
                {
                    "cmd": cmd_str,
                    "exit_code": 127,
                    "warnings_detected": [],
                    "error": str(exc),
                }
            )
            any_failed = True
            continue

        w_sig = scan_warnings(proc.stdout or "", proc.stderr or "", warning_patterns, fail_on_patterns)
        eff_code = int(proc.returncode)
        if eff_code == 0 and w_sig["warning_gate_failed"]:
            eff_code = 1
        entry: dict[str, Any] = {
            "cmd": cmd_str,
            "exit_code": eff_code,
            "warnings_detected": w_sig["warnings_detected"],
        }
        if eff_code == 127:
            entry["error"] = "command_not_found"
        elif w_sig["warning_gate_failed"] and proc.returncode == 0:
            entry["error"] = "warning_gate_failed"
        results.append(entry)
        if eff_code != 0:
            any_failed = True

    return results, any_failed


def resolve_task_blast_radius_files(
    repo_root: Path,
    goal_dir: Path,
    task_id: str,
    globs: list[str],
) -> list[str]:
    """Resolve blast-radius files touched by task implement/review_fix commits in PROGRESS.jsonl."""
    tid = str(task_id or "").strip()
    prog_path = goal_dir / "PROGRESS.jsonl"
    if not tid or not globs or not prog_path.is_file() or prog_path.is_symlink():
        return []

    commits: list[str] = []
    try:
        for line in prog_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            if str(obj.get("task_id") or obj.get("task") or "").strip() != tid:
                continue
            act = str(obj.get("action") or obj.get("delivery_type") or obj.get("phase") or "").strip().lower()
            if act not in {"implement", "review_fix", "done", "deliver"}:
                continue
            sha = str(obj.get("commit") or obj.get("commit_sha") or "").strip()
            if sha and sha not in commits:
                commits.append(sha)
    except OSError:
        return []

    touched: list[str] = []
    for sha in commits:
        proc = subprocess.run(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", sha],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            for p in proc.stdout.splitlines():
                p_clean = p.strip()
                if p_clean:
                    touched.append(p_clean)
    return filter_blast_radius_paths(touched, globs)


def compute_goal_diff_anchor(
    repo_root: Path,
    goal_dir: Path,
    default_branch: str,
    globs: list[str],
) -> dict[str, Any] | None:
    """Compute whole-goal diff anchor for T998 from earliest PROGRESS.jsonl commit^ (fallback merge-base)."""
    base_sha = ""
    prog_path = goal_dir / "PROGRESS.jsonl"
    if prog_path.is_file() and not prog_path.is_symlink():
        try:
            for line in prog_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                sha = str(obj.get("commit") or obj.get("commit_sha") or "").strip()
                if not sha:
                    continue
                chk = subprocess.run(
                    ["git", "rev-parse", "--verify", f"{sha}^"],
                    cwd=repo_root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                if chk.returncode == 0 and chk.stdout.strip():
                    base_sha = chk.stdout.strip()
                    break
        except OSError:
            pass

    if not base_sha:
        br = str(default_branch or "main").strip() or "main"
        for candidate in (br, f"origin/{br}"):
            mb = subprocess.run(
                ["git", "merge-base", candidate, "HEAD"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if mb.returncode == 0 and mb.stdout.strip():
                base_sha = mb.stdout.strip()
                break

    if not base_sha:
        return None

    df = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", base_sha, "HEAD", "--"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    product_paths: list[str] = []
    if df.returncode == 0 and df.stdout:
        for raw in df.stdout.split(b"\0"):
            if not raw:
                continue
            p = raw.decode("utf-8", errors="replace").replace("\\", "/").strip()
            if p and not p.startswith(".agents/"):
                product_paths.append(p)

    return {
        "base_sha": base_sha,
        "changed_files_count": len(product_paths),
        "blast_radius_files": filter_blast_radius_paths(product_paths, globs),
    }


def format_blast_radius_line(files: list[str], *, max_show: int = 5) -> str:
    """Format a compact factual line for touched blast-radius files; returns '' when empty."""
    cleaned = [str(f).strip() for f in files if isinstance(f, str) and f.strip()]
    if not cleaned:
        return ""
    shown = ", ".join(cleaned[:max_show])
    extra = len(cleaned) - max_show
    suffix = f" (+{extra} more)" if extra > 0 else ""
    return f"- Blast-radius files touched: {shown}{suffix}"


def format_goal_diff_anchor_line(anchor: dict[str, Any] | None) -> str:
    """Format a compact factual whole-goal diff command line for T998; returns '' when None."""
    if not isinstance(anchor, dict):
        return ""
    base = str(anchor.get("base_sha") or "").strip()
    if not base:
        return ""
    cnt = int(anchor.get("changed_files_count", 0) or 0)
    return f"- Whole-goal diff: git diff --stat {base[:12]}..HEAD ({cnt} files)"


_NON_PASS_STRUCTURED_STATES = frozenset(
    {"NOT_RUN", "UNKNOWN", "BLOCKED", "UNAVAILABLE", "NOT_INSTALLED", "SKIPPED", "FAIL", "FAILED", "PARTIAL", "PARTIAL_WITH_GAPS"}
)
_STRUCTURED_STATE_KEYS = ("status", "verdict", "execution", "availability")


def validate_structured_evidence_contract(
    repo_root: Path,
    obligation: dict[str, Any],
    result: dict[str, Any],
    *,
    expected_candidate_sha: str,
) -> str | None:
    """Validate OBSERVED/PASS against structured evidence schema and obligation contract (no prose regex matching)."""
    req_ev = obligation.get("required_evidence")
    ev_contract = obligation.get("evidence_contract")
    req_ev_dict: dict[str, Any] = {}
    if isinstance(req_ev, dict):
        req_ev_dict.update(req_ev)
    if isinstance(ev_contract, dict):
        for ck, cv in ev_contract.items():
            if ck == "required_keys" and isinstance(cv, list):
                existing_rk = req_ev_dict.get("required_keys")
                merged_rk: list[str] = []
                for src_list in (existing_rk if isinstance(existing_rk, list) else [], cv):
                    for item in src_list:
                        s_item = str(item)
                        if s_item not in merged_rk:
                            merged_rk.append(s_item)
                req_ev_dict["required_keys"] = merged_rk
            elif ck not in req_ev_dict or req_ev_dict[ck] in (None, "", [], {}):
                req_ev_dict[ck] = cv
    ev_format = str(req_ev_dict.get("format") or "").strip().lower()
    require_json_artifact = bool(
        req_ev_dict.get("require_structured_artifact") is True or ev_format == "json"
    )
    has_required_keys = isinstance(req_ev_dict.get("required_keys"), list) and len(req_ev_dict["required_keys"]) > 0
    has_structured_contract = bool(req_ev_dict) and (
        require_json_artifact or has_required_keys or bool(req_ev_dict.get("min_distinct_harnesses"))
    )

    art_rel = str(result.get("artifact") or "").strip()
    if not art_rel:
        return "missing artifact path for structured evidence validation" if req_ev_dict else None

    art_path = (repo_root / art_rel).resolve()
    try:
        art_path.relative_to(repo_root.resolve())
    except ValueError:
        return "evidence artifact path escapes repository root" if has_structured_contract else None
    if not art_path.is_file():
        return f"cited evidence artifact {art_rel!r} does not exist" if has_structured_contract else None

    suffix = art_path.suffix.lower()
    if require_json_artifact and suffix != ".json":
        return f"obligation requires structured JSON evidence artifact, got {art_rel!r}"

    if has_structured_contract and art_path.name.startswith("verify-"):
        return (
            f"obligation requires structured obligation evidence artifact, "
            f"cannot substitute verify receipt proxy {art_rel!r}"
        )

    if suffix != ".json" or art_path.name.startswith("verify-"):
        return None

    try:
        doc = json.loads(art_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return f"cited JSON artifact {art_rel} is unreadable/invalid JSON: {exc}"
    if not isinstance(doc, dict):
        return f"cited JSON artifact {art_rel} must be a JSON object"
    if not doc and req_ev_dict:
        return f"cited JSON artifact {art_rel} is empty ({{}}), cannot satisfy structured evidence contract"

    for key in _STRUCTURED_STATE_KEYS:
        val = doc.get(key)
        if isinstance(val, str) and val.strip().upper() in _NON_PASS_STRUCTURED_STATES:
            return f"cited artifact {art_rel} declares {key}={val!r}, which contradicts OBSERVED/PASS"

    summary = doc.get("summary")
    if isinstance(summary, dict):
        for key in _STRUCTURED_STATE_KEYS:
            val = summary.get(key)
            if isinstance(val, str) and val.strip().upper() in _NON_PASS_STRUCTURED_STATES:
                return f"cited artifact {art_rel} declares summary.{key}={val!r}, which contradicts OBSERVED/PASS"

    _FALSE_COMPLETION_BOOL_KEYS = frozenset({
        "completed",
        "passed",
        "all_passed",
        "verified",
        "reviewer_ran",
        "independent_review_ran",
    })

    def _failing_rc_signals(obj: Any, prefix: str = "") -> list[str]:
        bad: list[str] = []
        if isinstance(obj, dict):
            if obj.get("expected_failure") is True or obj.get("negative_test") is True:
                return bad
            for k, v in obj.items():
                ks = str(k)
                p = f"{prefix}.{ks}" if prefix else ks
                if isinstance(v, bool):
                    if ks in _FALSE_COMPLETION_BOOL_KEYS and v is False:
                        bad.append(f"{p}=false")
                elif isinstance(v, int):
                    if (ks.endswith("_rc") or ks in {"exit_code", "returncode", "rc"}) and v != 0:
                        bad.append(f"{p}={v}")
                    elif ks == "failed" and v > 0:
                        bad.append(f"{p}={v}")
                elif isinstance(v, (dict, list)):
                    bad.extend(_failing_rc_signals(v, p))
        elif isinstance(obj, list):
            for idx, item in enumerate(obj):
                bad.extend(_failing_rc_signals(item, f"{prefix}[{idx}]"))
        return bad

    ev_cand = doc.get("candidate_sha")
    if req_ev_dict and expected_candidate_sha and (ev_cand is None or not str(ev_cand).strip()):
        return f"cited artifact {art_rel} missing required candidate_sha (expected {expected_candidate_sha!r})"
    if ev_cand is not None and str(ev_cand).strip() != expected_candidate_sha:
        ev_cand_s = str(ev_cand).strip()
        tree_equivalent = False
        if expected_candidate_sha and ev_cand_s and re.fullmatch(r"[0-9a-f]{7,40}", ev_cand_s):
            try:
                from . import auto_exec as _auto_exec
                expected_tree = _auto_exec.compute_product_tree_digest(repo_root, ref=expected_candidate_sha)
                ev_tree = _auto_exec.compute_product_tree_digest(repo_root, ref=ev_cand_s)
                doc_tree = str(doc.get("product_tree_digest") or "").strip()
                if expected_tree and ev_tree == expected_tree and (not doc_tree or doc_tree == expected_tree):
                    tree_equivalent = True
            except Exception:
                tree_equivalent = False
        if not tree_equivalent:
            return f"cited artifact {art_rel} candidate_sha={ev_cand!r} != release candidate {expected_candidate_sha!r}"

    # Reject any structured JSON claiming PASS when nested/top-level required exit codes are non-zero.
    top_claims_pass = any(
        isinstance(doc.get(k), str) and doc.get(k).strip().upper() in {"PASS", "PASSED", "OK", "OBSERVED"}
        for k in _STRUCTURED_STATE_KEYS
    )
    top_rc_failures = _failing_rc_signals(doc)
    if top_rc_failures and (top_claims_pass or req_ev_dict):
        return (
            f"cited artifact {art_rel} claims PASS/satisfies contract but contains non-zero exit/failure signals: "
            f"{', '.join(top_rc_failures[:6])}"
        )

    req_keys = req_ev_dict.get("required_keys")
    if isinstance(req_keys, list):
        missing = [str(k) for k in req_keys if k not in doc or doc.get(k) in (None, "", [], {})]
        if missing:
            return f"cited artifact {art_rel} missing required contract keys: {', '.join(missing)}"

    min_h = req_ev_dict.get("min_distinct_harnesses")
    if isinstance(min_h, int) and min_h > 0:
        runs = doc.get("harness_runs")
        if not isinstance(runs, list):
            return f"cited artifact {art_rel} missing structured harness_runs list (need >= {min_h})"
        passing_harnesses: set[str] = set()
        for r in runs:
            if not isinstance(r, dict):
                continue
            hname = str(r.get("harness") or "").strip().lower()
            if not hname:
                continue
            if r.get("executed") is not True or str(r.get("status") or "").strip().upper() != "PASS":
                continue
            run_rc_failures = _failing_rc_signals(r)
            if run_rc_failures:
                return (
                    f"cited artifact {art_rel} harness_run {hname!r} declares PASS with non-zero exit/failure signals: "
                    f"{', '.join(run_rc_failures)}"
                )
            passing_harnesses.add(hname)
        if len(passing_harnesses) < min_h:
            return (
                f"cited artifact {art_rel} proves only {len(passing_harnesses)} passing harness(es) "
                f"{sorted(passing_harnesses)}, obligation requires >= {min_h}"
            )

    return None


_OBSERVATION_CONTRADICTION_RE = re.compile(
    r"(?:\b(?:never\s+ran|did\s+not\s+run|not\s+executed|not\s+completed|remained\s+todo|stayed\s+todo|was\s+not\s+reviewed|reviewer\s+(?:never|did\s+not)\s+run)\b|未完成|未运行|未执行|未审查|停留在\s*TODO|尚未完成)",
    re.IGNORECASE,
)


def validate_release_result_evidence(
    repo_root: Path,
    obligation_id: str,
    obligation: dict[str, Any],
    result: dict[str, Any],
    *,
    expected_candidate_sha: str,
    shared_non_json_counts: dict[str, int],
    expected_goal_id: str = "",
) -> list[str]:
    """Check structured evidence contracts and reject unattributed shared non-JSON rubber-stamp logs."""
    prefix = f"release: {obligation_id}"
    errs: list[str] = []
    obs_text = str(result.get("observation") or "")
    m_contra = _OBSERVATION_CONTRADICTION_RE.search(obs_text)
    if m_contra:
        errs.append(
            f"{prefix}: observation contradicts OBSERVED/PASS ({m_contra.group(0)!r})"
        )
    art_rel_check = str(result.get("artifact") or "").strip()
    if art_rel_check and Path(art_rel_check).suffix.lower() == ".json":
        art_p_check = (repo_root / art_rel_check).resolve()
        if art_p_check.is_file() and not art_p_check.is_symlink():
            try:
                art_doc_check = json.loads(art_p_check.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                art_doc_check = None
            if isinstance(art_doc_check, dict):
                ev_gid = str(art_doc_check.get("goal_id") or "").strip()
                if expected_goal_id and ev_gid and ev_gid != expected_goal_id:
                    errs.append(
                        f"{prefix}: cited artifact {art_rel_check} goal_id={ev_gid!r} != {expected_goal_id!r}"
                    )
                ev_oid = str(art_doc_check.get("obligation_id") or "").strip()
                if ev_oid and ev_oid != obligation_id:
                    errs.append(
                        f"{prefix}: cited artifact {art_rel_check} obligation_id={ev_oid!r} != {obligation_id!r}"
                    )
    contract_err = validate_structured_evidence_contract(
        repo_root, obligation, result, expected_candidate_sha=expected_candidate_sha
    )
    if contract_err:
        errs.append(f"{prefix}: evidence contract mismatch: {contract_err}")

    supp = result.get("supporting_artifacts")
    has_structured_supporting = False
    if isinstance(supp, list):
        for srel in supp:
            if not isinstance(srel, str) or not srel.strip():
                continue
            sp = Path(srel.strip())
            if sp.suffix.lower() == ".json" and not sp.name.startswith("verify-"):
                has_structured_supporting = True
                s_err = validate_structured_evidence_contract(
                    repo_root,
                    obligation,
                    {**result, "artifact": srel.strip()},
                    expected_candidate_sha=expected_candidate_sha,
                )
                if s_err:
                    errs.append(f"{prefix}: supporting evidence contract mismatch: {s_err}")

    art_rel = str(result.get("artifact") or "").strip()
    if (
        obligation.get("environment") == "TARGET"
        and shared_non_json_counts.get(art_rel, 0) >= 2
        and not has_structured_supporting
    ):
        art_p = (repo_root / art_rel).resolve()
        art_txt = art_p.read_text(encoding="utf-8", errors="ignore") if art_p.is_file() else ""
        if obligation_id not in art_txt:
            errs.append(
                f"{prefix}: shared non-JSON artifact {art_rel!r} (reused across {shared_non_json_counts[art_rel]} obligations) "
                f"does not record an explicit entry for {obligation_id} and no dedicated structured JSON proof is attached"
            )
    return errs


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


def _codex_sandbox_mode_for_slice(
    mode: str,
    task_id: str = "",
    write_scope: list[str] | tuple[str, ...] | None = None,
) -> str:
    """Return conservative Codex sandbox mode for a slice role (W529-C1)."""
    tid = str(task_id or "").strip().upper()
    m = str(mode or "").strip().upper()
    if m == "REVIEW" or "AUDIT" in m or tid == "T999":
        return "read-only"
    if tid in {"T001", "T998"}:
        if m in {"IMPLEMENT", "REWORK"} and write_scope and any(str(p).strip() for p in write_scope):
            return "workspace-write"
        return "read-only"
    if m in {"IMPLEMENT", "REWORK"}:
        return "workspace-write"
    return "read-only"


def _extract_json_object_from_text(text: str) -> dict[str, Any] | None:
    """Extract a JSON object (dict) from raw JSON, a fenced ```json block, or the last top-level {...} object."""
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    fenced_matches = re.findall(r"```(?:json)?\s*(.*?)\s*```", raw, flags=re.IGNORECASE | re.DOTALL)
    for block in reversed(fenced_matches):
        try:
            obj = json.loads(block.strip())
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    decoder = json.JSONDecoder()
    last_dict: dict[str, Any] | None = None
    idx = 0
    while idx < len(raw):
        brace = raw.find("{", idx)
        if brace < 0:
            break
        try:
            obj, end_idx = decoder.raw_decode(raw, brace)
            if isinstance(obj, dict):
                last_dict = obj
            idx = max(brace + 1, end_idx)
        except ValueError:
            idx = brace + 1
    return last_dict


def _build_harness_argv(
    harness: str,
    harness_cmd: str,
    prompt: str,
    *,
    session_reuse: bool = False,
    native_session_id: str | None = None,
    cwd: Path | None = None,
    sandbox_mode: str | None = None,
    ephemeral: bool = False,
    output_last_message: Path | None = None,
) -> list[str] | str:
    if harness_cmd.strip():
        if is_windows():
            return harness_cmd
        return build_shell_argv(harness_cmd)
    h = harness.strip().lower()
    sid = str(native_session_id or "").strip() or None
    if h == "codex":
        cd_args = ["-C", str(cwd)] if cwd is not None else []
        if session_reuse and sid:
            # `codex exec resume` does not accept `-s`/`--sandbox`; never pass `--ephemeral` on resume.
            return ["codex", "exec", *cd_args, "resume", sid, "--json", prompt]
        extra_flags: list[str] = []
        if sandbox_mode:
            extra_flags.extend(["-s", sandbox_mode])
        if ephemeral:
            extra_flags.append("--ephemeral")
        if output_last_message is not None:
            extra_flags.extend(["-o", str(output_last_message)])
        if session_reuse:
            return ["codex", "exec", *cd_args, *extra_flags, "--json", prompt]
        return ["codex", "exec", *cd_args, *extra_flags, prompt]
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


_ALLOWED_BASE_ENV_KEYS = frozenset({
    "PATH",
    "LANG",
    "TERM",
    "TMPDIR",
    "TEMP",
    "TMP",
    "USER",
    "LOGNAME",
    "SHELL",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "WINDIR",
    "NO_COLOR",
    "FORCE_COLOR",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "VIRTUAL_ENV",
    "PYTHONPATH",
})

_ALLOWED_PROVIDER_API_KEY_ENV_KEYS = frozenset({
    "OPENAI_API_KEY",
    "XROUTER_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "OLLAMA_HOST",
})

_HARNESS_NON_CREDENTIAL_CONFIG_PATHS = (
    (".codex", "config.toml"),
    (".claude", "settings.json"),
    (".config", "opencode", "opencode.json"),
    (".config", "opencode", "opencode.jsonc"),
)

_HARNESS_AUTH_CONFIG_PATHS = (
    (".codex", "auth.json"),
    (".local", "share", "opencode", "auth.json"),
)


def _session_worker_home_tag(repo_root: Path, goal_id: str, task_id: str, role: str) -> str:
    """Return a deterministic safe directory tag for a persisted same-role session worker HOME."""
    def _clean(val: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(val or "").strip()).strip("-.")
        return cleaned or "default"

    repo_tag = _clean(repo_root.name)[:24]
    goal_tag = _clean(goal_id)[:24]
    task_tag = _clean(task_id)[:24]
    role_tag = _clean(role).lower()[:24]
    return f"worker-session-{repo_tag}-{goal_tag}-{role_tag}-{task_tag}"


def _alloc_isolated_worker_home(repo_root: Path, tag: str) -> Path:
    """Allocate a per-slice isolated HOME outside system /tmp when possible (avoids CLI /tmp helper-binary blocks)."""
    real_home = Path.home()
    tmp_prefix = str(Path(tempfile.gettempdir()).resolve())
    cand_base = real_home / ".cache" / "forge-worker-homes"
    try:
        cand_base_res = str(cand_base.resolve())
        if not cand_base_res.startswith(tmp_prefix) and os.access(real_home, os.W_OK):
            target = cand_base / tag
            target.mkdir(parents=True, exist_ok=True)
            return target
    except OSError:
        pass
    target = repo_root / ".tmp" / tag
    target.mkdir(parents=True, exist_ok=True)
    return target


def build_isolated_worker_env(
    base_env: dict[str, str],
    *,
    isolated_home: Path | None = None,
    strip_driver_credentials: bool = True,
    copy_auth: bool = False,
    extra_allowlist: list[str] | tuple[str, ...] | set[str] | frozenset[str] | None = None,
) -> dict[str, str]:
    """Construct a least-privilege worker environment via an explicit allowlist."""
    del strip_driver_credentials  # Kept for call-site compatibility; allowlist always excludes Driver/unknown secrets.
    extra = {str(k) for k in (extra_allowlist or ()) if str(k)}
    worker_env: dict[str, str] = {}
    for key, val in base_env.items():
        if key == "CODEX_HOME" or key == "GH_TOKEN" or key == "GITHUB_TOKEN" or key.startswith("FORGE_DRIVER_"):
            continue
        if (
            key in _ALLOWED_BASE_ENV_KEYS
            or key.startswith("LC_")
            or key in _ALLOWED_PROVIDER_API_KEY_ENV_KEYS
            or key in extra
        ):
            worker_env[key] = val
    if isolated_home is not None:
        real_home = Path(base_env.get("HOME", "")).expanduser() if base_env.get("HOME") else Path.home()
        isolated_home.mkdir(parents=True, exist_ok=True)
        config_paths = list(_HARNESS_NON_CREDENTIAL_CONFIG_PATHS)
        if copy_auth:
            config_paths.extend(_HARNESS_AUTH_CONFIG_PATHS)
        for rel_parts in config_paths:
            src = real_home.joinpath(*rel_parts)
            if src.is_file():
                dst = isolated_home.joinpath(*rel_parts)
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copy2(src, dst)
                except OSError:
                    pass
        codex_home = isolated_home / ".codex"
        codex_home.mkdir(parents=True, exist_ok=True)
        worker_env["HOME"] = str(isolated_home)
        worker_env["CODEX_HOME"] = str(codex_home)
        worker_env["XDG_CONFIG_HOME"] = str(isolated_home / ".config")
        worker_env["XDG_CACHE_HOME"] = str(isolated_home / ".cache")
        worker_env["NPM_CONFIG_CACHE"] = str(isolated_home / ".npm-cache")
        worker_env["PIP_CACHE_DIR"] = str(isolated_home / ".pip-cache")
        worker_env["FORGE_ISOLATED_HOME"] = str(isolated_home)
    return worker_env


_VERIFY_ENV_VOLATILE_KEYS = frozenset({
    "_",
    "SHLVL",
    "OLDPWD",
    "PWD",
    "TERM_SESSION_ID",
    "WINDOWID",
    "STY",
    "TMUX",
    "TMUX_PANE",
    "SSH_TTY",
    "GPG_TTY",
    "LINES",
    "COLUMNS",
    "FORGE_OWNER",
    "FORGE_EPOCH",
    "FORGE_LEASE_EPOCH",
    "FORGE_FENCING_TOKEN",
    "FORGE_TASK_ID",
    "FORGE_GOAL_ID",
    "FORGE_BASE_SHA",
    "FORGE_RESULT_FILE",
    "FORGE_PROMPT_FILE",
    "FORGE_EXECUTION_CONTRACT_FILE",
    "FORGE_WORKER_PROMPT_FILE",
    "FORGE_FORCE_VERIFY",
})


def compute_verify_env_fingerprint(repo_root: Path) -> str:
    """Compute a conservative, stack-neutral, credential-safe environment fingerprint.

    Hashes the full normalized process environment (excluding only volatile shell
    and Forge invocation-envelope metadata) plus runtime/prefix metadata so any
    project-defined env var change (e.g. APP_MODE, NODE_ENV, RUSTFLAGS, feature
    flags) invalidates same-task verification reuse without hardcoding any
    language/framework or leaking env keys/values into receipts or logs.
    """
    import platform

    env_hasher = hashlib.sha256()
    for k in sorted(os.environ.keys()):
        if k in _VERIFY_ENV_VOLATILE_KEYS or k.startswith("FORGE_SESSION_"):
            continue
        v = os.environ.get(k, "")
        env_hasher.update(k.encode("utf-8", errors="replace"))
        env_hasher.update(b"\0")
        env_hasher.update(v.encode("utf-8", errors="replace"))
        env_hasher.update(b"\0")

    prefix_mtimes: dict[str, int] = {}
    for label, raw_dir in (
        ("sys_prefix", str(sys.prefix or "")),
        ("virtual_env", os.environ.get("VIRTUAL_ENV", "")),
    ):
        if raw_dir:
            try:
                st = Path(raw_dir).stat()
                prefix_mtimes[label] = int(st.st_mtime_ns)
            except OSError:
                pass

    payload = {
        "schema_version": 2,
        "platform": sys.platform,
        "machine": platform.machine().lower(),
        "python_ver": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "python_exec": str(sys.executable or ""),
        "env_sha256": env_hasher.hexdigest(),
        "prefix_mtimes": prefix_mtimes,
        "repo_root": str(repo_root.resolve()),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def normalize_verify_cmd_for_match(cmd: str) -> str:
    """Canonicalize verify_cmd strings across POSIX/Windows shell quoting & path separators for proof matching."""
    raw = str(cmd or "").strip()
    if not raw:
        return ""
    cleaned = raw.replace('\\"', '"').replace("\\'", "'")
    cleaned = re.sub(r"\\+", "/", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned
