#!/usr/bin/env python3
"""Deterministic verification signal scanning, glob matching, and receipt validation (stdlib-only)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from . import config_policy

# Full CSI ANSI escape sequence pattern (colors, cursor movement, line erase, etc.)
ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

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


def get_signal_config(repo_root: Path) -> dict[str, Any]:
    """Load protocol verification-signal and invariant settings from repo config."""
    cfg = config_policy.load_config(repo_root)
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
    warn_res = _compile_patterns(warning_patterns)
    fail_res = _compile_patterns(fail_on_patterns)

    warnings_detected: list[str] = []
    warnings_count = 0
    warning_gate_failed = False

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
                if len(warnings_detected) < max_lines:
                    warnings_detected.append(line.strip()[:max_line_len])

    return {
        "warnings_detected": warnings_detected,
        "warnings_count": warnings_count,
        "warning_gate_failed": warning_gate_failed,
        "warning_config_sha256": compute_warning_config_sha256(warning_patterns, fail_on_patterns),
    }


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


def validate_receipt_signals(
    repo_root: Path,
    receipt: dict[str, Any],
    task_id: str,
) -> list[str]:
    """Validate warning_gate_failed, warning_config_sha256, and invariant_config_sha256 in a receipt.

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

    sig_cfg = get_signal_config(repo_root)
    fail_on_patterns = sig_cfg["fail_on_warning_patterns"]
    warning_patterns = sig_cfg["verify_warning_patterns"]
    invariant_cmds = sig_cfg["invariant_cmds"]
    blast_globs = sig_cfg["high_blast_radius_globs"]
    timeout_sec = sig_cfg["invariant_timeout_seconds"]

    if fail_on_patterns:
        expected_w_sha = compute_warning_config_sha256(warning_patterns, fail_on_patterns)
        recorded_w_sha = str(receipt.get("warning_config_sha256") or "").strip()
        if not recorded_w_sha or recorded_w_sha != expected_w_sha:
            errors.append(
                f"verify-proof: stale or missing warning_config_sha256 in verify-{tid}.json "
                f"(recorded={recorded_w_sha[:12] or 'missing'} != expected={expected_w_sha[:12]}; "
                f"re-run `python3 .agents/scripts/proto.py run-verify --task-id {tid}`)"
            )

    if invariant_cmds:
        expected_i_sha = compute_invariant_config_sha256(invariant_cmds, blast_globs, timeout_sec)
        recorded_i_sha = str(receipt.get("invariant_config_sha256") or "").strip()
        if not recorded_i_sha or recorded_i_sha != expected_i_sha:
            errors.append(
                f"verify-proof: stale or missing invariant_config_sha256 in verify-{tid}.json "
                f"(recorded={recorded_i_sha[:12] or 'missing'} != expected={expected_i_sha[:12]}; "
                f"re-run `python3 .agents/scripts/proto.py run-verify --task-id {tid}`)"
            )
        inv_results = receipt.get("invariant_results")
        if isinstance(inv_results, list):
            for entry in inv_results:
                if isinstance(entry, dict) and entry.get("exit_code") not in (0, None):
                    cmd_str = str(entry.get("cmd") or "").strip()
                    errors.append(
                        f"verify-proof: invariant_cmd failed in verify-{tid}.json "
                        f"(cmd={cmd_str!r}, exit_code={entry.get('exit_code')})"
                    )

    return errors


def load_task_verify_warnings(repo_root: Path, goal_rel: str, task_id: str) -> list[str]:
    """Load non-empty warnings_detected from a task's verify receipt if present."""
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
    raw = data.get("warnings_detected")
    if not isinstance(raw, list):
        return []
    return [str(x).strip() for x in raw if isinstance(x, str) and x.strip()]


def format_verify_warnings_line(warnings: list[str], *, max_show: int = 3) -> str:
    """Format a compact factual line for worker prompts; returns '' when empty."""
    cleaned = [str(w).strip() for w in warnings if isinstance(w, str) and w.strip()]
    if not cleaned:
        return ""
    shown = "; ".join(cleaned[:max_show])
    extra = len(cleaned) - max_show
    suffix = f" (+{extra} more)" if extra > 0 else ""
    return f"- Verify warnings observed ({len(cleaned)}): {shown}{suffix}"
