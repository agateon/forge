"""Legal-source causal epoch validation for Goal PROGRESS state changes (V6B2-C3)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

BOOTSTRAP_LEGAL_SOURCES = frozenset({"init-goal", "activate-goal"})
PENDING_COMMIT_VALUES = frozenset({"pending"})
COORDINATION_REL = ".agents/coordination.json"
LOCK_REL = ".agents/lock.json"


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


def _json_epochs(obj: Any) -> set[int]:
    out: set[int] = set()
    if not isinstance(obj, dict):
        return out
    for key in ("fencing_token", "lease_epoch", "epoch"):
        val = obj.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            out.add(val)
    leases = obj.get("leases")
    if isinstance(leases, dict):
        for lease in leases.values():
            if isinstance(lease, dict):
                for key in ("lease_epoch", "fencing_token"):
                    val = lease.get(key)
                    if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
                        out.add(val)
    return out


def parse_progress_text(text: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except ValueError:
            entries.append({"_lineno": lineno, "_invalid": True})
            continue
        if isinstance(obj, dict):
            obj = dict(obj)
            obj["_lineno"] = lineno
            entries.append(obj)
        else:
            entries.append({"_lineno": lineno, "_invalid": True})
    return entries


def collect_state_epoch_sources(repo_root: Path, ref: str = "HEAD") -> dict[str, Any]:
    legal_epochs: set[int] = set()
    commit_epochs: dict[str, set[int]] = {}
    rev = str(ref or "HEAD").strip() or "HEAD"
    log = _git(
        repo_root,
        "log",
        "--format=@@@%H",
        "-p",
        "--unified=0",
        rev,
        "--",
        COORDINATION_REL,
        LOCK_REL,
    )
    if log.returncode == 0:
        current = ""
        for line in log.stdout.splitlines():
            if line.startswith("@@@"):
                current = line[3:].strip()
                commit_epochs.setdefault(current, set())
                continue
            if not current or line.startswith("+++") or not line.startswith("+"):
                continue
            for match in re.finditer(r'"(?:fencing_token|lease_epoch)"\s*:\s*(\d+)', line):
                num = int(match.group(1))
                legal_epochs.add(num)
                commit_epochs[current].add(num)
    for rel in (COORDINATION_REL, LOCK_REL):
        path = repo_root / rel
        if not path.is_file():
            continue
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        legal_epochs.update(_json_epochs(obj))
    return {"legal_epochs": legal_epochs, "commit_epochs": commit_epochs}


def state_epochs_at_commit(
    repo_root: Path,
    commit: str,
    cache: dict[str, set[int] | None] | None = None,
) -> set[int] | None:
    raw = str(commit or "").strip()
    if not raw or raw.lower() in PENDING_COMMIT_VALUES:
        return None
    if cache is not None and raw in cache:
        return cache[raw]
    resolved = _git(repo_root, "rev-parse", "--verify", f"{raw}^{{commit}}")
    if resolved.returncode != 0:
        if cache is not None:
            cache[raw] = None
        return None
    sha = resolved.stdout.strip()
    if cache is not None and sha in cache:
        cache[raw] = cache[sha]
        return cache[sha]
    epochs: set[int] = set()
    found = False
    for rel in (COORDINATION_REL, LOCK_REL):
        show = _git(repo_root, "show", f"{sha}:{rel}")
        if show.returncode != 0:
            continue
        try:
            obj = json.loads(show.stdout)
        except ValueError:
            continue
        found = True
        epochs.update(_json_epochs(obj))
    result: set[int] | None = epochs if found else set()
    if cache is not None:
        cache[raw] = result
        cache[sha] = result
    return result


def validate_progress_entries(
    entries: list[dict[str, Any]],
    *,
    legal_source_epochs: set[int] | None = None,
    source_state_lookup: Callable[[str], set[int] | None] | None = None,
    report_from_index: int = 0,
) -> list[str]:
    """Validate legal source and causal consistency of PROGRESS state changes.

    Rejects commit=pending, duplicate bootstrap entries, unsourced epoch jumps/gaps,
    and unsourced epoch stalls/regressions instead of comparing max epoch equality.
    """
    errors: list[str] = []
    prev_epoch: int | None = None
    prev_action = ""
    prev_node = ""
    seen_boot_nodes: set[str] = set()
    seen_non_bootstrap = False
    first_epoch: int | None = None
    bootstrap_count = 0

    for idx, entry in enumerate(entries):
        emit = idx >= report_from_index
        line_no = int(entry.get("_lineno") or idx + 1) if isinstance(entry, dict) else idx + 1

        def _err(code: str, msg: str) -> None:
            if emit:
                errors.append(f"{code}: PROGRESS line {line_no}: {msg}")

        if not isinstance(entry, dict):
            _err("CAUSAL_EPOCH_INVALID_ENTRY", "entry is not a JSON object")
            continue
        if entry.get("_invalid"):
            _err("CAUSAL_EPOCH_INVALID_ENTRY", "entry is not valid JSON")
            continue
        epoch_raw = entry.get("epoch")
        if isinstance(epoch_raw, bool) or not isinstance(epoch_raw, int) or epoch_raw < 0:
            _err("CAUSAL_EPOCH_INVALID_EPOCH", f"epoch must be a non-negative integer (got {epoch_raw!r})")
            continue
        epoch = epoch_raw
        action = str(entry.get("action") or "").strip()
        node = str(entry.get("node") or "").strip()
        task_id = str(entry.get("task_id") or "").strip()
        commit = str(entry.get("commit") or "").strip()
        pending = (not commit) or commit.lower() in PENDING_COMMIT_VALUES
        if pending:
            _err(
                "CAUSAL_EPOCH_PENDING_COMMIT",
                f"action={action!r} task={task_id!r} node={node!r} has unresolved commit={commit!r}",
            )

        if action == "bootstrap":
            if node not in BOOTSTRAP_LEGAL_SOURCES:
                _err(
                    "CAUSAL_EPOCH_ILLEGAL_BOOTSTRAP_SOURCE",
                    f"bootstrap node {node!r} is not a legal source ({sorted(BOOTSTRAP_LEGAL_SOURCES)})",
                )
            if node in seen_boot_nodes:
                _err(
                    "CAUSAL_EPOCH_DUPLICATE_BOOTSTRAP",
                    f"duplicate bootstrap from source {node!r} at epoch {epoch}",
                )
            if seen_non_bootstrap:
                _err(
                    "CAUSAL_EPOCH_DUPLICATE_BOOTSTRAP",
                    f"bootstrap from {node!r} appears after work already started",
                )
            if first_epoch is None:
                first_epoch = epoch
            elif epoch != first_epoch:
                _err(
                    "CAUSAL_EPOCH_DUPLICATE_BOOTSTRAP",
                    f"bootstrap epoch {epoch} does not match initial epoch {first_epoch}",
                )
            bootstrap_count += 1
            if bootstrap_count > len(BOOTSTRAP_LEGAL_SOURCES):
                _err(
                    "CAUSAL_EPOCH_DUPLICATE_BOOTSTRAP",
                    f"multiple bootstrap entries found (count={bootstrap_count})",
                )
            seen_boot_nodes.add(node)
        else:
            seen_non_bootstrap = True

        if prev_epoch is not None:
            if epoch < prev_epoch:
                _err(
                    "CAUSAL_EPOCH_UNSOURCED_STALL",
                    f"epoch regressed/stalled from {prev_epoch} to {epoch} for action={action!r}",
                )
            elif epoch > prev_epoch:
                if legal_source_epochs is not None:
                    if epoch not in legal_source_epochs:
                        _err(
                            "CAUSAL_EPOCH_UNSOURCED_JUMP",
                            f"epoch jumped {prev_epoch}->{epoch} without legal source state carrying epoch {epoch}",
                        )
                    else:
                        missing = [e for e in range(prev_epoch + 1, epoch) if e not in legal_source_epochs]
                        if missing:
                            _err(
                                "CAUSAL_EPOCH_UNSOURCED_JUMP",
                                f"epoch jump {prev_epoch}->{epoch} skips unsourced epochs {missing}",
                            )
                if source_state_lookup is not None and not pending and action != "bootstrap":
                    states = source_state_lookup(commit)
                    if states is None:
                        _err(
                            "CAUSAL_EPOCH_UNSOURCED_JUMP",
                            f"entry commit {commit!r} cannot be resolved as a legal source",
                        )
                    elif epoch not in states:
                        _err(
                            "CAUSAL_EPOCH_UNSOURCED_JUMP",
                            f"entry commit {commit!r} state epochs {sorted(states)} do not carry epoch {epoch}",
                        )
            else:
                is_bootstrap_pair = prev_action == "bootstrap" and action == "bootstrap" and prev_node != node
                if not is_bootstrap_pair:
                    if legal_source_epochs is not None and epoch not in legal_source_epochs:
                        _err(
                            "CAUSAL_EPOCH_UNSOURCED_STALL",
                            f"epoch {epoch} stalled for action={action!r} without legal source epoch",
                        )
                    if source_state_lookup is not None and not pending:
                        states = source_state_lookup(commit)
                        if states is None or epoch not in states:
                            _err(
                                "CAUSAL_EPOCH_UNSOURCED_STALL",
                                f"reused epoch {epoch} at commit {commit!r} lacks legal source state carrying {epoch}",
                            )
                    elif legal_source_epochs is None and source_state_lookup is None:
                        _err(
                            "CAUSAL_EPOCH_UNSOURCED_STALL",
                            f"epoch {epoch} stalled across non-bootstrap action={action!r} without legal source",
                        )
        else:
            if action != "bootstrap" and source_state_lookup is not None and not pending:
                states = source_state_lookup(commit)
                if states is None or epoch not in states:
                    _err(
                        "CAUSAL_EPOCH_UNSOURCED_STALL",
                        f"initial entry epoch {epoch} at commit {commit!r} lacks legal source state",
                    )

        prev_epoch = epoch
        prev_action = action
        prev_node = node

    return errors


def _current_worktree_epochs(repo_root: Path) -> set[int]:
    epochs: set[int] = set()
    for rel in (COORDINATION_REL, LOCK_REL):
        path = repo_root / rel
        if not path.is_file():
            continue
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        epochs.update(_json_epochs(obj))
    return epochs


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
    sources = collect_state_epoch_sources(repo_root, ref=ref)
    cache: dict[str, set[int] | None] = {}
    ref_clean = str(ref or "").strip().upper()
    worktree_epochs = _current_worktree_epochs(repo_root) if ref_clean in {"", "HEAD", "WORKTREE"} else set()
    ref_states = state_epochs_at_commit(repo_root, ref or "HEAD", cache) or set()
    base_states = ref_states | worktree_epochs

    def _lookup(commit: str) -> set[int] | None:
        states = state_epochs_at_commit(repo_root, commit, cache)
        if states is not None:
            return states | base_states
        return None

    return validate_progress_entries(
        entries,
        legal_source_epochs=sources["legal_epochs"],
        source_state_lookup=_lookup,
        report_from_index=report_from_index,
    )


__all__ = [
    "BOOTSTRAP_LEGAL_SOURCES",
    "collect_state_epoch_sources",
    "parse_progress_text",
    "state_epochs_at_commit",
    "validate_progress_causality",
    "validate_progress_entries",
]
