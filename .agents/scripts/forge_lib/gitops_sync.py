"""Git synchronization layer for runtime loop and packaged gitops facade.

All Git writes are non-force: integration branches only advance via fast-forward
syncs or expected-head checked pushes, preserving existing Git CAS guarantees.
Branch authority delegates to ``config_policy.resolve_effective_integration_branch``
so patterns/allowed branches stay identical across CLI and bundled loop paths.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

from . import config_policy


class GitSyncError(RuntimeError):
    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details

    def as_payload(self) -> dict[str, Any]:
        return {"ok": False, "error": str(self), "error_code": self.code, **self.details}


def run_git(repo_root: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def head_sha(repo_root: Path) -> str:
    proc = run_git(repo_root, "rev-parse", "--verify", "HEAD")
    return proc.stdout.strip() if proc.returncode == 0 else ""


def current_branch(repo_root: Path) -> str:
    proc = run_git(repo_root, "symbolic-ref", "--quiet", "--short", "HEAD")
    return proc.stdout.strip() if proc.returncode == 0 else ""


def has_origin(repo_root: Path) -> bool:
    proc = run_git(repo_root, "remote", "get-url", "origin")
    return proc.returncode == 0 and bool(proc.stdout.strip())


def resolve_integration_branch(repo_root: Path) -> str:
    env_branch = os.environ.get("FORGE_INTEGRATION_BRANCH", "").strip()
    return config_policy.resolve_effective_integration_branch(repo_root, explicit_branch=env_branch)


def fetch_branch(repo_root: Path, branch: str, *, remote: str = "origin") -> str:
    proc = run_git(repo_root, "fetch", "--no-tags", remote, f"refs/heads/{branch}")
    if proc.returncode != 0:
        raise GitSyncError(
            "FETCH_FAILED",
            f"git fetch {remote} {branch} failed: {proc.stderr.strip() or proc.stdout.strip()}",
            branch=branch,
            remote=remote,
        )
    fetch_head = run_git(repo_root, "rev-parse", "FETCH_HEAD")
    sha = fetch_head.stdout.strip()
    if fetch_head.returncode != 0 or not sha:
        raise GitSyncError("FETCH_HEAD_MISSING", f"Unable to resolve FETCH_HEAD after fetching {branch}")
    return sha


def is_ancestor(repo_root: Path, ancestor: str, descendant: str) -> bool:
    if not ancestor or not descendant:
        return False
    proc = run_git(repo_root, "merge-base", "--is-ancestor", ancestor, descendant)
    return proc.returncode == 0


def sync_integration_branch(
    repo_root: Path,
    *,
    branch: str | None = None,
    remote: str = "origin",
) -> dict[str, Any]:
    """Fast-forward the current integration branch to the live remote ref (never force)."""
    target_branch = (branch or resolve_integration_branch(repo_root)).strip()
    if not has_origin(repo_root):
        return {
            "ok": True,
            "skipped": True,
            "reason": "NO_ORIGIN",
            "branch": target_branch,
            "changed": False,
        }
    active = current_branch(repo_root)
    if active != target_branch:
        return {
            "ok": False,
            "skipped": True,
            "error": f"Active branch {active or '(detached)'!r} is not integration branch {target_branch!r}",
            "error_code": "WRONG_BRANCH",
            "branch": target_branch,
            "active_branch": active,
            "changed": False,
        }
    before = head_sha(repo_root)
    try:
        remote_sha = fetch_branch(repo_root, target_branch, remote=remote)
    except GitSyncError as exc:
        return exc.as_payload()
    merge = run_git(repo_root, "merge", "--ff-only", "FETCH_HEAD")
    if merge.returncode != 0:
        return {
            "ok": False,
            "error": f"Cannot fast-forward {target_branch} to {remote_sha[:12]}: {merge.stderr.strip()}",
            "error_code": "NON_FAST_FORWARD",
            "branch": target_branch,
            "local_sha": before,
            "remote_sha": remote_sha,
            "changed": False,
        }
    after = head_sha(repo_root)
    if after != remote_sha:
        return {
            "ok": False,
            "error": f"Local head {after[:12]} does not match remote tip {remote_sha[:12]} after sync",
            "error_code": "SYNC_MISMATCH",
            "branch": target_branch,
            "local_sha": after,
            "remote_sha": remote_sha,
            "changed": after != before,
        }
    return {
        "ok": True,
        "skipped": False,
        "branch": target_branch,
        "before_sha": before,
        "after_sha": after,
        "remote_sha": remote_sha,
        "changed": after != before,
    }


def push_cas(
    repo_root: Path,
    *,
    branch: str | None = None,
    remote: str = "origin",
    expected_remote_sha: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Non-force expected-head CAS push of current HEAD to ``origin/<branch>``."""
    target_branch = (branch or resolve_integration_branch(repo_root)).strip()
    local_head = head_sha(repo_root)
    if not local_head:
        return {"ok": False, "error": "Repository has no HEAD commit", "error_code": "MISSING_HEAD"}
    if not has_origin(repo_root):
        return {"ok": False, "error": "No origin remote configured", "error_code": "NO_ORIGIN"}
    try:
        remote_sha = fetch_branch(repo_root, target_branch, remote=remote)
    except GitSyncError as exc:
        if exc.code == "FETCH_FAILED":
            remote_sha = ""
        else:
            return exc.as_payload()
    if expected_remote_sha is not None and remote_sha != expected_remote_sha:
        return {
            "ok": False,
            "error": f"Remote {remote}/{target_branch} moved to {remote_sha[:12] or '(new)'} (expected {expected_remote_sha[:12]})",
            "error_code": "REMOTE_HEAD_MOVED",
            "remote_sha": remote_sha,
            "expected_remote_sha": expected_remote_sha,
        }
    if remote_sha and not is_ancestor(repo_root, remote_sha, local_head):
        return {
            "ok": False,
            "error": f"Push would not be fast-forward ({remote_sha[:12]} is not an ancestor of {local_head[:12]})",
            "error_code": "NON_FAST_FORWARD",
            "remote_sha": remote_sha,
            "local_sha": local_head,
        }
    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "branch": target_branch,
            "local_sha": local_head,
            "remote_sha": remote_sha,
            "pushed": False,
        }
    push = run_git(repo_root, "push", remote, f"HEAD:refs/heads/{target_branch}")
    if push.returncode != 0:
        return {
            "ok": False,
            "error": f"git push failed: {push.stderr.strip() or push.stdout.strip()}",
            "error_code": "PUSH_FAILED",
            "branch": target_branch,
            "local_sha": local_head,
            "remote_sha": remote_sha,
        }
    readback = fetch_branch(repo_root, target_branch, remote=remote)
    if readback != local_head:
        return {
            "ok": False,
            "error": f"Remote readback {readback[:12]} does not match pushed head {local_head[:12]}",
            "error_code": "PUSH_READBACK_MISMATCH",
            "local_sha": local_head,
            "remote_sha": readback,
        }
    return {
        "ok": True,
        "branch": target_branch,
        "local_sha": local_head,
        "remote_sha": readback,
        "previous_remote_sha": remote_sha,
        "pushed": True,
    }


_EXEC_MASK = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH


def mirror_runtime_assets(
    repo_root: Path,
    *,
    manifest_path: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Deterministically mirror ``runtime/`` manifest assets into ``.agents/`` byte-for-byte."""
    manifest_file = manifest_path or (repo_root / "runtime" / "manifest.json")
    if not manifest_file.is_file():
        return {"ok": False, "error": f"Missing runtime manifest: {manifest_file}", "error_code": "MISSING_MANIFEST"}
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": f"Invalid runtime manifest: {exc}", "error_code": "INVALID_MANIFEST"}
    assets = manifest.get("runtime_assets") if isinstance(manifest, dict) else None
    if not isinstance(assets, list):
        return {"ok": False, "error": "runtime_assets must be a list", "error_code": "INVALID_MANIFEST"}
    updated: list[str] = []
    unchanged: list[str] = []
    missing: list[str] = []
    for entry in assets:
        if not isinstance(entry, dict):
            continue
        src_rel = str(entry.get("src") or "").replace("\\", "/")
        dst_rel = str(entry.get("dst") or "").replace("\\", "/")
        if not src_rel or not dst_rel:
            continue
        src = repo_root / src_rel
        dst = repo_root / dst_rel
        if not src.is_file():
            missing.append(src_rel)
            continue
        data = src.read_bytes()
        want_exec = bool(entry.get("executable"))
        expected_mode_bits = _EXEC_MASK if want_exec else 0
        content_equal = dst.is_file() and dst.read_bytes() == data
        mode_equal = dst.is_file() and (dst.stat().st_mode & _EXEC_MASK) == expected_mode_bits
        if content_equal and mode_equal:
            unchanged.append(dst_rel)
            continue
        if not dry_run:
            if not content_equal:
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
            if not mode_equal:
                mode = dst.stat().st_mode
                dst.chmod(mode | _EXEC_MASK if want_exec else mode & ~_EXEC_MASK)
        updated.append(dst_rel)
    return {
        "ok": not missing,
        "dry_run": dry_run,
        "updated": updated,
        "unchanged_count": len(unchanged),
        "missing": missing,
        **({"error_code": "MISSING_SOURCE"} if missing else {}),
    }


__all__ = [
    "GitSyncError",
    "current_branch",
    "fetch_branch",
    "has_origin",
    "head_sha",
    "is_ancestor",
    "mirror_runtime_assets",
    "push_cas",
    "resolve_integration_branch",
    "run_git",
    "sync_integration_branch",
]
