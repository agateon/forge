"""Legal-source causal epoch validation with cited-commit ancestry checks."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Callable

from ._runtime_bridge import load_forge_lib

_PENDING_COMMITS = frozenset({"pending"})


def _ops():
    return load_forge_lib("gates_ops")


def _git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _resolve_commit(repo_root: Path, ref: str) -> str:
    raw = str(ref or "").strip()
    if not raw or raw.lower() in _PENDING_COMMITS:
        return ""
    proc = _git(repo_root, "rev-parse", "--verify", f"{raw}^{{commit}}")
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _is_ancestor(repo_root: Path, commit_sha: str, target_sha: str) -> bool:
    if not commit_sha or not target_sha:
        return False
    if commit_sha == target_sha:
        return True
    return _git(repo_root, "merge-base", "--is-ancestor", commit_sha, target_sha).returncode == 0


def _ancestry_epochs(
    repo_root: Path,
    commit_sha: str,
    commit_epochs: dict[str, set[int]],
    cache: dict[str, set[int] | None],
) -> set[int] | None:
    if commit_sha in cache:
        return cache[commit_sha]
    rev_list = _git(repo_root, "rev-list", commit_sha)
    if rev_list.returncode != 0:
        cache[commit_sha] = None
        return None
    epochs: set[int] = set()
    for line in rev_list.stdout.splitlines():
        ancestor = line.strip()
        if ancestor in commit_epochs:
            epochs.update(commit_epochs[ancestor])
    cache[commit_sha] = epochs
    return epochs


def _jump_ancestry_errors(
    repo_root: Path,
    entries: list[dict[str, Any]],
    *,
    commit_epochs: dict[str, set[int]],
    target_sha: str,
    report_from_index: int,
    existing_errors: list[str],
) -> list[str]:
    """Reject epoch jumps whose skipped epochs exist only outside the cited commit ancestry."""
    errors: list[str] = []
    cache: dict[str, set[int] | None] = {}
    prev_epoch: int | None = None
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict) or entry.get("_invalid"):
            continue
        epoch_raw = entry.get("epoch")
        if isinstance(epoch_raw, bool) or not isinstance(epoch_raw, int) or epoch_raw < 0:
            continue
        epoch = epoch_raw
        line_no = int(entry.get("_lineno") or idx + 1)
        if prev_epoch is not None and epoch > prev_epoch and idx >= report_from_index:
            commit = str(entry.get("commit") or "").strip()
            pending = (not commit) or commit.lower() in _PENDING_COMMITS
            if not pending:
                sha = _resolve_commit(repo_root, commit)
                if sha and _is_ancestor(repo_root, sha, target_sha):
                    ancestry = _ancestry_epochs(repo_root, sha, commit_epochs, cache)
                    if ancestry is not None:
                        missing = [e for e in range(prev_epoch + 1, epoch) if e not in ancestry]
                        prefix = f"CAUSAL_EPOCH_UNSOURCED_JUMP: PROGRESS line {line_no}:"
                        if missing and not any(err.startswith(prefix) for err in existing_errors):
                            errors.append(
                                f"{prefix} epoch jump {prev_epoch}->{epoch} skips unsourced epochs "
                                f"{missing} in cited commit ancestry"
                            )
        prev_epoch = epoch
    return errors


def parse_progress_text(text: str) -> list[dict[str, Any]]:
    return _ops().parse_progress_text(text)


def collect_state_epoch_sources(repo_root: Path, ref: str = "HEAD") -> dict[str, Any]:
    return _ops().collect_state_epoch_sources(repo_root, ref=ref)


def state_epochs_at_commit(
    repo_root: Path,
    commit: str,
    cache: dict[str, set[int] | None] | None = None,
) -> set[int] | None:
    return _ops().state_epochs_at_commit(repo_root, commit, cache)


def validate_progress_entries(
    entries: list[dict[str, Any]],
    *,
    legal_source_epochs: set[int] | None = None,
    source_state_lookup: Callable[[str], set[int] | None] | None = None,
    report_from_index: int = 0,
) -> list[str]:
    return _ops().validate_progress_entries(
        entries,
        legal_source_epochs=legal_source_epochs,
        source_state_lookup=source_state_lookup,
        report_from_index=report_from_index,
    )


def validate_progress_causality(
    repo_root: Path,
    entries: list[dict[str, Any]],
    *,
    ref: str = "HEAD",
    report_from_index: int = 0,
    goal_id: str = "",
) -> list[str]:
    if not entries:
        return []
    ops = _ops()
    sources = ops.collect_state_epoch_sources(repo_root, ref=ref)
    target_sha = _resolve_commit(repo_root, ref) or _resolve_commit(repo_root, "HEAD")
    cache: dict[str, set[int] | None] = {}

    def _lookup(commit: str) -> set[int] | None:
        raw = str(commit or "").strip()
        if not raw or raw.lower() in _PENDING_COMMITS:
            return None
        sha = _resolve_commit(repo_root, raw)
        if not sha or not _is_ancestor(repo_root, sha, target_sha):
            return None
        return ops.state_epochs_at_commit(repo_root, sha, cache)

    errors = ops.validate_progress_entries(
        entries,
        legal_source_epochs=sources["legal_epochs"],
        source_state_lookup=_lookup,
        report_from_index=report_from_index,
    )
    errors.extend(
        _jump_ancestry_errors(
            repo_root,
            entries,
            commit_epochs=sources["commit_epochs"],
            target_sha=target_sha,
            report_from_index=report_from_index,
            existing_errors=errors,
        )
    )
    return errors


__all__ = [
    "BOOTSTRAP_LEGAL_SOURCES",
    "collect_state_epoch_sources",
    "parse_progress_text",
    "state_epochs_at_commit",
    "validate_progress_causality",
    "validate_progress_entries",
]

BOOTSTRAP_LEGAL_SOURCES = frozenset({"init-goal", "activate-goal"})
