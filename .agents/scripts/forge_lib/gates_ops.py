"""Governance gates: legal-source causal epoch validation and targeted review packets (V6B2-C3)."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

try:
    from . import coordination, state_store, verify_binding
except ImportError:  # pragma: no cover - standalone sibling loading
    import importlib.util as _importlib_util

    def _load_sibling(_name: str):
        _p = Path(__file__).resolve().with_name(f"{_name}.py")
        _spec = _importlib_util.spec_from_file_location(f"forge_lib_{_name}", _p)
        if _spec is None or _spec.loader is None:
            raise ImportError(f"Unable to load {_name} from {_p}")
        _mod = _importlib_util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod

    coordination = _load_sibling("coordination")
    state_store = _load_sibling("state_store")
    verify_binding = _load_sibling("verify_binding")

_PROTO: Any = None


def bind_facade(facade: Any) -> None:
    global _PROTO
    _PROTO = facade


BOOTSTRAP_LEGAL_SOURCES = frozenset({"init-goal", "activate-goal"})
PENDING_COMMIT_VALUES = frozenset({"pending"})
EPOCH_GATE_RULES: dict[str, str] = {
    "pending_commit": "Reject unresolved commit=pending PROGRESS entries.",
    "duplicate_bootstrap": "Reject duplicate or out-of-order bootstrap entries.",
    "unsourced_epoch_jump": "Reject epoch jumps/gaps without legal source commits.",
    "unsourced_epoch_stall": "Reject epoch regression/stall without legal source state.",
}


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


def collect_state_epoch_sources(repo_root: Path, ref: str = "HEAD") -> dict[str, Any]:
    """Collect legal source epochs from reachable Git state commits plus the current worktree."""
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
        ".agents/coordination.json",
        ".agents/lock.json",
    )
    if log.returncode == 0:
        current = ""
        for line in log.stdout.splitlines():
            if line.startswith("@@@"):
                current = line[3:].strip()
                commit_epochs.setdefault(current, set())
                continue
            if not current or line.startswith("+++"):
                continue
            if not line.startswith("+"):
                continue
            for match in re.finditer(r'"(?:fencing_token|lease_epoch)"\s*:\s*(\d+)', line):
                num = int(match.group(1))
                legal_epochs.add(num)
                commit_epochs[current].add(num)
    for rel in (coordination.COORDINATION_REL, ".agents/lock.json"):
        path = repo_root / rel
        if not path.is_file():
            continue
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        epochs = _json_epochs(obj)
        legal_epochs.update(epochs)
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
    for rel in (coordination.COORDINATION_REL, ".agents/lock.json"):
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
    """Causal-consistency epoch validation over PROGRESS.jsonl entries (legal source, not max-equality)."""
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
        commit_lower = commit.lower()
        pending = (not commit) or (commit_lower in PENDING_COMMIT_VALUES)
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
            if node == "activate-goal" and "init-goal" not in seen_boot_nodes:
                _err(
                    "CAUSAL_EPOCH_BOOTSTRAP_ORDER",
                    "activate-goal bootstrap appeared before init-goal bootstrap",
                )
            if node == "init-goal" and "activate-goal" in seen_boot_nodes:
                _err(
                    "CAUSAL_EPOCH_BOOTSTRAP_ORDER",
                    "init-goal bootstrap appeared after activate-goal bootstrap",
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
                if source_state_lookup is not None and not pending:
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
                        f"epoch {epoch} stalled across action={action!r} without legal source",
                    )
        else:
            if legal_source_epochs is not None and epoch not in legal_source_epochs:
                _err(
                    "CAUSAL_EPOCH_UNSOURCED_JUMP",
                    f"initial entry epoch {epoch} for action={action!r} lacks legal source epoch",
                )
            if source_state_lookup is not None and not pending:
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
    for rel in (coordination.COORDINATION_REL, ".agents/lock.json"):
        path = repo_root / rel
        if not path.is_file():
            continue
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        epochs.update(_json_epochs(obj))
    return epochs


def _commit_is_reachable(repo_root: Path, commit_sha: str, target_sha: str) -> bool:
    if not commit_sha or not target_sha:
        return False
    if commit_sha == target_sha:
        return True
    proc = _git(repo_root, "merge-base", "--is-ancestor", commit_sha, target_sha)
    return proc.returncode == 0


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
            pending = (not commit) or commit.lower() in PENDING_COMMIT_VALUES
            if not pending:
                sha = _commit_sha(repo_root, commit)
                if sha and _commit_is_reachable(repo_root, sha, target_sha):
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
    target_sha = _commit_sha(repo_root, ref) or _commit_sha(repo_root, "HEAD")
    cache: dict[str, set[int] | None] = {}

    def _lookup(commit: str) -> set[int] | None:
        # Causality is per-entry: the cited commit must itself be reachable from
        # the evaluated ref and its own state epochs must carry the claimed epoch.
        # Unreachable side-history commits can never legally source an epoch, and
        # current ref/worktree epochs are never unioned into historical state.
        raw = str(commit or "").strip()
        if not raw or raw.lower() in PENDING_COMMIT_VALUES:
            return None
        resolved = _git(repo_root, "rev-parse", "--verify", f"{raw}^{{commit}}")
        if resolved.returncode != 0:
            return None
        sha = resolved.stdout.strip()
        if not _commit_is_reachable(repo_root, sha, target_sha):
            return None
        return state_epochs_at_commit(repo_root, sha, cache)

    errors = validate_progress_entries(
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


def _scope_to_regex(pattern: str) -> re.Pattern[str]:
    i = 0
    out = ["^"]
    while i < len(pattern):
        if pattern[i : i + 3] == "**/":
            out.append("(?:.*/)?")
            i += 3
        elif pattern[i : i + 2] == "**":
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def path_in_write_scope(path: str, write_scope: list[str]) -> bool:
    norm = path.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    if not write_scope:
        return False
    for raw in write_scope:
        pat = str(raw).replace("\\", "/").strip()
        while pat.startswith("./"):
            pat = pat[2:]
        if not pat:
            continue
        if norm == pat or _scope_to_regex(pat).match(norm):
            return True
    return False


def _commit_sha(repo_root: Path, ref: str) -> str:
    raw = str(ref or "").strip()
    if not raw:
        return ""
    proc = _git(repo_root, "rev-parse", "--verify", f"{raw}^{{commit}}")
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _changed_files(repo_root: Path, base_ref: str, head_ref: str) -> tuple[list[str], str]:
    files: set[str] = set()
    base = str(base_ref or "").strip()
    head = str(head_ref or "").strip()
    if base and base.lower() != "auto":
        worktree_head = not head or head.upper() in {"WORKTREE", "AUTO"} or head == "HEAD"
        if worktree_head:
            proc = _git(repo_root, "diff", "--name-only", "--no-renames", base, "--")
        else:
            proc = _git(repo_root, "diff", "--name-only", "--no-renames", base, head, "--")
        if proc.returncode != 0:
            return [], f"git diff failed for base={base!r} head={head!r}: {proc.stderr.strip()}"
        files.update(line.strip() for line in proc.stdout.splitlines() if line.strip())
        if worktree_head:
            untracked = _git(repo_root, "ls-files", "--others", "--exclude-standard")
            if untracked.returncode != 0:
                return [], f"git ls-files failed: {untracked.stderr.strip()}"
            files.update(line.strip() for line in untracked.stdout.splitlines() if line.strip())
    else:
        proc = _git(repo_root, "diff", "--name-only", "--no-renames", "HEAD", "--")
        if proc.returncode != 0:
            return [], f"git diff failed against HEAD: {proc.stderr.strip()}"
        files.update(line.strip() for line in proc.stdout.splitlines() if line.strip())
        untracked = _git(repo_root, "ls-files", "--others", "--exclude-standard")
        if untracked.returncode != 0:
            return [], f"git ls-files failed: {untracked.stderr.strip()}"
        files.update(line.strip() for line in untracked.stdout.splitlines() if line.strip())
    tmp_prefix = ".tmp/"
    return sorted(f for f in files if f and not f.startswith(tmp_prefix) and "/__pycache__/" not in f and not f.startswith("__pycache__/")), ""


def _head_full(repo_root: Path, ref: str) -> str:
    target = ref if ref and ref.upper() not in {"WORKTREE", "AUTO"} else "HEAD"
    return _commit_sha(repo_root, target)


def _task_cumulative_base(repo_root: Path, candidate_sha: str, goal_id: str, task_id: str) -> str:
    """Return the parent of the earliest implementation commit for this task.

    Rework candidates must be reviewed cumulatively from before the first
    ``forge(implement): <goal>/<task>`` commit, not only from the latest
    rework delta.
    """
    if not candidate_sha or not goal_id or not task_id:
        return ""
    prefix = f"forge(implement): {goal_id}/{task_id}"
    proc = _git(repo_root, "log", "--format=%H%x09%s", candidate_sha)
    if proc.returncode != 0:
        return ""
    earliest = ""
    for line in proc.stdout.splitlines():
        if "\t" not in line:
            continue
        sha, subject = line.split("\t", 1)
        if subject == prefix or subject.startswith(prefix + " "):
            earliest = sha.strip()
    if not earliest:
        return ""
    parent = _git(repo_root, "rev-parse", "--verify", f"{earliest}^1^{{commit}}")
    return parent.stdout.strip() if parent.returncode == 0 and parent.stdout.strip() else ""


def _resolve_base(
    repo_root: Path,
    base_ref: str,
    *,
    task_status: str = "",
    task_id: str = "",
    goal_id: str = "",
) -> str:
    raw = str(base_ref or "").strip()
    if raw and raw.lower() != "auto":
        return raw
    candidate_sha = ""
    base_source = ""
    coord = repo_root / ".agents" / "coordination.json"
    if coord.is_file():
        try:
            obj = json.loads(coord.read_text(encoding="utf-8"))
            leases = obj.get("leases") if isinstance(obj, dict) else {}
            if isinstance(leases, dict):
                selected: dict[str, Any] | None = None
                if goal_id and task_id:
                    keyed = leases.get(f"{goal_id}/{task_id}")
                    if isinstance(keyed, dict):
                        selected = keyed
                if selected is None and task_id:
                    for lease in leases.values():
                        if (
                            isinstance(lease, dict)
                            and str(lease.get("task_id") or "").strip() == task_id
                            and str(lease.get("base_sha") or "").strip()
                        ):
                            selected = lease
                            break
                if selected is None:
                    for lease in leases.values():
                        if isinstance(lease, dict) and str(lease.get("base_sha") or "").strip():
                            selected = lease
                            break
                if isinstance(selected, dict) and str(selected.get("base_sha") or "").strip():
                    candidate_sha = str(selected["base_sha"]).strip()
                    base_source = "lease"
        except (OSError, ValueError):
            pass
    if not candidate_sha:
        try:
            lock, _ = state_store.load_lock_state(repo_root)
            if isinstance(lock, dict) and lock.get("base_sha"):
                candidate_sha = str(lock["base_sha"]).strip()
                base_source = "lock"
        except Exception:
            pass
    if not candidate_sha:
        return "HEAD"
    if base_source == "lease":
        cumulative = _task_cumulative_base(repo_root, candidate_sha, goal_id, task_id)
        if cumulative:
            return cumulative
        if str(task_status or "").strip().upper() in {"IN_REVIEW", "DONE"}:
            parent = _git(repo_root, "rev-parse", "--verify", f"{candidate_sha}^1^{{commit}}")
            if parent.returncode == 0 and parent.stdout.strip():
                return parent.stdout.strip()
    return candidate_sha


def _load_tasks_module():
    try:
        from . import fsm_ops as _fsm
    except ImportError:  # pragma: no cover
        import importlib.util as _importlib_util

        p = Path(__file__).resolve().with_name("fsm_ops.py")
        spec = _importlib_util.spec_from_file_location("forge_lib_fsm_ops_gates", p)
        if spec is None or spec.loader is None:
            raise ImportError("Unable to load fsm_ops.py")
        _fsm = _importlib_util.module_from_spec(spec)
        spec.loader.exec_module(_fsm)
    return _fsm


def _read_state_file(repo_root: Path, rel_path: str, snapshot_ref: str = "") -> tuple[bool, str]:
    rel = str(rel_path or "").replace("\\", "/").strip().lstrip("/")
    if not rel:
        return False, ""
    if snapshot_ref:
        proc = _git(repo_root, "show", f"{snapshot_ref}:{rel}")
        if proc.returncode != 0:
            return False, ""
        return True, proc.stdout
    path = repo_root / rel
    if path.is_symlink() or not path.is_file():
        return False, ""
    try:
        return True, path.read_text(encoding="utf-8")
    except OSError:
        return False, ""


def _goal_rel_for_packet(
    repo_root: Path,
    goal_id: str | None,
    snapshot_ref: str = "",
) -> str:
    gid_clean = str(goal_id or "").strip()
    if gid_clean:
        candidate = f".agents/goals/{gid_clean}"
        present, _ = _read_state_file(repo_root, f"{candidate}/TASKS.yaml", snapshot_ref)
        if present:
            return candidate
    try:
        goal_dir = state_store.resolve_goal_dir(repo_root, goal_id=goal_id)
    except Exception:
        goal_dir = repo_root / ".agents" / "current"
    try:
        return goal_dir.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return ".agents/current"


def _build_gate_report(
    repo_root: Path,
    goal_id: str,
    task_id: str,
    task_obj: dict[str, Any] | None,
    *,
    ref: str = "HEAD",
    goal_dir: Path | None = None,
    goal_rel: str = "",
    snapshot_ref: str = "",
) -> dict[str, Any]:
    if not goal_rel:
        if goal_dir is None:
            goal_dir = state_store.resolve_goal_dir(repo_root, goal_id=goal_id or None)
        try:
            goal_rel = goal_dir.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            goal_rel = ""
    progress_text = ""
    if goal_rel:
        present, progress_text = _read_state_file(repo_root, f"{goal_rel}/PROGRESS.jsonl", snapshot_ref)
        if not present:
            progress_text = ""
    entries = parse_progress_text(progress_text)
    gate_ref = snapshot_ref or str(ref or "HEAD").strip() or "HEAD"

    pre_verify_errors: list[str] = []
    receipt_obj: dict[str, Any] | None = None
    if task_obj and goal_rel:
        receipt_present, receipt_text = _read_state_file(
            repo_root, f"{goal_rel}/evidence/verify-{task_id}.json", snapshot_ref
        )
        if receipt_present:
            try:
                parsed_receipt = json.loads(receipt_text)
            except ValueError as exc:
                pre_verify_errors.append(f"verify-proof: invalid verify-{task_id}.json ({exc})")
            else:
                if isinstance(parsed_receipt, dict):
                    receipt_obj = parsed_receipt
                else:
                    pre_verify_errors.append(f"verify-proof: invalid verify-{task_id}.json (not an object)")

    try:
        from agateon_forge.engine.gates import GateContext, run_gates

        ctx = GateContext(
            repo_root=repo_root,
            goal_id=goal_id,
            task_id=task_id,
            task_obj=task_obj,
            verify_cmd=str((task_obj or {}).get("verify_cmd") or "").strip(),
            receipt=receipt_obj,
            env_fingerprint=str((receipt_obj or {}).get("env_fingerprint") or ""),
            progress_entries=entries,
            report_from_index=0,
            ref=gate_ref,
        )
        report = run_gates(ctx, names=["causal_epoch", "verification_binding"])
        if isinstance(report, dict) and isinstance(report.get("results"), dict):
            if pre_verify_errors:
                v_errs = list(report["results"].get("verification_binding") or [])
                v_errs = pre_verify_errors + v_errs
                report["results"]["verification_binding"] = v_errs
                violations = [
                    item for errs in report["results"].values() for item in errs
                ]
                report["violations"] = violations
                report["ok"] = not violations
            return report
    except Exception:
        pass

    gate_results: dict[str, list[str]] = {}
    gate_results["causal_epoch"] = validate_progress_causality(
        repo_root, entries, ref=gate_ref, report_from_index=0, goal_id=goal_id
    )
    verify_errors = list(pre_verify_errors)
    if task_obj and receipt_obj is not None:
        verify_errors.extend(
            verify_binding.validate_receipt_binding(
                repo_root,
                receipt_obj,
                goal_id=goal_id,
                task_id=task_id,
                task_obj=task_obj,
                verify_cmd=str(task_obj.get("verify_cmd") or "").strip(),
                env_fingerprint=str(receipt_obj.get("env_fingerprint") or ""),
                candidate_ref=gate_ref,
                ref=gate_ref if gate_ref != "HEAD" else "",
            )
        )
    gate_results["verification_binding"] = verify_errors
    violations = [item for errs in gate_results.values() for item in errs]
    return {
        "ok": not violations,
        "rules": sorted(gate_results),
        "results": gate_results,
        "violations": violations,
    }


def build_review_packet(
    repo_root: Path,
    *,
    task_id: str,
    goal_id: str | None = None,
    base_ref: str = "auto",
    head_ref: str = "HEAD",
) -> dict[str, Any]:
    """Build a deterministic targeted review package for one task (never mutates state)."""
    tid = str(task_id or "").strip()
    if not tid:
        return {"schema_version": 1, "ok": False, "error_code": "TASK_ID_REQUIRED", "error": "--task-id is required"}
    base_raw = str(base_ref if base_ref is not None else "auto").strip() or "auto"
    head = str(head_ref or "HEAD").strip() or "HEAD"
    if base_raw.lower() != "auto" and not _commit_sha(repo_root, base_raw):
        return {
            "schema_version": 1,
            "ok": False,
            "error_code": "BASE_REF_UNRESOLVED",
            "error": f"Unable to resolve base ref {base_raw!r} to a commit",
        }
    head_lookup = "HEAD" if head.upper() in {"WORKTREE", "AUTO"} else head
    if not _commit_sha(repo_root, head_lookup):
        return {
            "schema_version": 1,
            "ok": False,
            "error_code": "HEAD_REF_UNRESOLVED",
            "error": f"Unable to resolve head ref {head!r} to a commit",
        }
    fsm = _load_tasks_module()
    head_full = _head_full(repo_root, head)
    current_head = _head_full(repo_root, "HEAD")
    snapshot_ref = head_full if head_full and head_full != current_head else ""
    gid_clean = str(goal_id or "").strip()
    goal_rel = _goal_rel_for_packet(repo_root, goal_id, snapshot_ref)
    tasks_rel = f"{goal_rel}/TASKS.yaml"
    tasks_present, tasks_text = _read_state_file(repo_root, tasks_rel, snapshot_ref)
    if not tasks_present:
        return {
            "schema_version": 1,
            "ok": False,
            "error_code": "TASKS_NOT_FOUND",
            "error": f"Missing {tasks_rel}" + (f" at {snapshot_ref[:12]}" if snapshot_ref else ""),
        }
    parsed = fsm.parse_tasks_yaml(tasks_text)
    gid = str(parsed.get("goal_id") or goal_id or goal_rel.rsplit("/", 1)[-1]).strip()
    task_obj = next((t for t in parsed.get("tasks", []) if str(t.get("id") or "").strip() == tid), None)
    if task_obj is None:
        return {
            "schema_version": 1,
            "ok": False,
            "error_code": "TASK_NOT_FOUND",
            "error": f"Task {tid!r} not found in {tasks_rel}"
            + (f" at {snapshot_ref[:12]}" if snapshot_ref else ""),
            "goal_id": gid,
            "task_id": tid,
        }
    resolved_base = _resolve_base(
        repo_root,
        base_ref,
        task_status=str(task_obj.get("status") or ""),
        task_id=tid,
        goal_id=gid,
    )
    if not _commit_sha(repo_root, resolved_base):
        return {
            "schema_version": 1,
            "ok": False,
            "error_code": "BASE_REF_UNRESOLVED",
            "error": f"Unable to resolve base ref {resolved_base!r} to a commit",
            "goal_id": gid,
            "task_id": tid,
        }
    changed, diff_error = _changed_files(repo_root, resolved_base, head)
    if diff_error:
        return {
            "schema_version": 1,
            "ok": False,
            "error_code": "DIFF_FAILED",
            "error": diff_error,
            "goal_id": gid,
            "task_id": tid,
        }
    write_scope = [str(x).replace("\\", "/") for x in (task_obj.get("write_scope") or []) if str(x).strip()]
    in_scope = [f for f in changed if path_in_write_scope(f, write_scope)]
    out_scope = [f for f in changed if f not in in_scope]

    obligations: dict[str, Any] = {}
    clauses = [str(c).strip() for c in (task_obj.get("clauses") or []) if str(c).strip()]
    acc_rel = f"{goal_rel}/ACCEPTANCE.json"
    acc_present, acc_text = _read_state_file(repo_root, acc_rel, snapshot_ref)
    if acc_present:
        try:
            acc = json.loads(acc_text)
            all_obs = acc.get("obligations") if isinstance(acc, dict) else {}
            if isinstance(all_obs, dict):
                for oid, ob in all_obs.items():
                    oid_s = str(oid).strip()
                    ob_ref = str(ob.get("refines") or "").strip() if isinstance(ob, dict) else ""
                    if not clauses or oid_s in clauses or (ob_ref and ob_ref in clauses):
                        obligations[oid_s] = ob
        except (OSError, ValueError):
            obligations = {}

    receipt_summary: dict[str, Any] = {"present": False}
    receipt_rel = f"{goal_rel}/evidence/verify-{tid}.json"
    receipt_present, receipt_text = _read_state_file(repo_root, receipt_rel, snapshot_ref)
    if receipt_present:
        try:
            rec = json.loads(receipt_text)
            if isinstance(rec, dict):
                receipt_summary = {
                    "present": True,
                    "path": receipt_rel,
                    "exit_code": rec.get("exit_code"),
                    "verify_cmd": rec.get("verify_cmd"),
                    "receipt_sha256": rec.get("receipt_sha256"),
                    "head_sha": rec.get("head_sha"),
                    "candidate_sha": rec.get("candidate_sha"),
                    "verification_input_digest": rec.get("verification_input_digest") or rec.get("input_digest"),
                    "scope_digest": rec.get("scope_digest"),
                    "claimed_goal_revision": rec.get("claimed_goal_revision"),
                    "reused_from_task": rec.get("reused_from_task"),
                }
        except (OSError, ValueError):
            receipt_summary = {"present": True, "path": receipt_rel, "error": "invalid JSON"}

    gate_report = _build_gate_report(
        repo_root,
        gid,
        tid,
        task_obj,
        ref=head_full or head,
        goal_rel=goal_rel,
        snapshot_ref=snapshot_ref,
    )
    bdd = [str(x) for x in (task_obj.get("bdd_criteria") or []) if str(x).strip()]
    review_focus = [
        f"Verify task {tid} satisfies its BDD criteria and mapped acceptance obligations.",
        "Confirm changes stay within write_scope and independent review rules.",
        "Re-check verify receipt binding (verify_cmd, input/scope digests, candidate, claimed_goal_revision).",
    ]
    targeted_scope = {
        "goal_id": gid,
        "task_id": tid,
        "title": str(task_obj.get("title") or ""),
        "task_status": str(task_obj.get("status") or ""),
        "clauses": clauses,
        "bdd_criteria": bdd,
        "write_scope": write_scope,
        "verify_cmd": str(task_obj.get("verify_cmd") or "").strip(),
        "base_ref": resolved_base,
        "head_ref": head,
        "candidate_sha": head_full,
        "changed_files": changed,
        "in_scope_changed_files": in_scope,
        "out_of_scope_changed_files": out_scope,
        "acceptance_obligations": obligations,
        "verify_receipt": receipt_summary,
        "review_focus": review_focus,
    }
    return {
        "schema_version": 1,
        "ok": True,
        "command": "review-packet",
        "goal_id": gid,
        "task_id": tid,
        "targeted_review_scope": targeted_scope,
        "gates": gate_report,
        "review_contract": {
            "verdicts": ["APPROVE", "REJECT"],
            "required_fields": [
                "verdict",
                "summary",
                "required_obligations_passed",
                "findings",
                "reviewer_session_id",
            ],
            "finding_severities": {"P0": "always blocks", "P1": "always blocks", "P2": "non-blocking", "P3": "optional"},
            "independence": "Reviewer must be independent from the implementing node/session.",
        },
    }


def cmd_review_packet(
    repo_root: Path,
    *,
    task_id: str,
    goal_id: str | None = None,
    base_ref: str = "auto",
    head_ref: str = "HEAD",
    as_json: bool = False,
) -> int:
    packet = build_review_packet(
        repo_root,
        task_id=task_id,
        goal_id=goal_id,
        base_ref=base_ref,
        head_ref=head_ref,
    )
    ok = bool(packet.get("ok"))
    if as_json:
        print(json.dumps(packet, ensure_ascii=False, indent=2))
    elif not ok:
        print(f"[proto] FAIL: {packet.get('error') or packet.get('error_code')}")
    else:
        scope = packet["targeted_review_scope"]
        print(
            f"[proto] review-packet {packet['goal_id']}/{packet['task_id']} "
            f"changed={len(scope['changed_files'])} in_scope={len(scope['in_scope_changed_files'])} "
            f"gates_ok={packet['gates']['ok']}"
        )
    return 0 if ok else 2


__all__ = [
    "BOOTSTRAP_LEGAL_SOURCES",
    "EPOCH_GATE_RULES",
    "build_review_packet",
    "cmd_review_packet",
    "collect_state_epoch_sources",
    "parse_progress_text",
    "path_in_write_scope",
    "state_epochs_at_commit",
    "validate_progress_causality",
    "validate_progress_entries",
]
