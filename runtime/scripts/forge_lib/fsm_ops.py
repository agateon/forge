"""FSM core constants, YAML parser, scope/branch helpers, lock state, next/lock/verify/unlock."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

if __package__:
    from . import auto_exec, verify_signals, config_policy, coordination, hosting, research_evidence, state_store, verify_binding
else:
    import importlib.util as _importlib_util
    from pathlib import Path as _Path

    def _load_sibling(_name: str):
        _p = _Path(__file__).resolve().with_name(f'{_name}.py')
        _spec = _importlib_util.spec_from_file_location(f'forge_lib_{_name}', _p)
        if _spec is None or _spec.loader is None:
            raise ImportError(f'Unable to load {_name} from {_p}')
        _mod = _importlib_util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod

    auto_exec = _load_sibling('auto_exec')
    config_policy = _load_sibling('config_policy')
    coordination = _load_sibling('coordination')
    hosting = _load_sibling('hosting')
    verify_binding = _load_sibling('verify_binding')
    research_evidence = _load_sibling('research_evidence')
    state_store = _load_sibling('state_store')

_PROTO: Any = None


def bind_facade(facade: Any) -> None:
    global _PROTO
    _PROTO = facade


def _f(name: str) -> Any:
    if _PROTO is None:
        raise RuntimeError(f"{__name__} facade not bound before accessing {name}")
    return getattr(_PROTO, name)


VALID_LOCK_STATUSES = {"unlocked", "locked", "releasing", "completed", "halted"}

VALID_TASK_STATUSES = {"TODO", "IN_PROGRESS", "IN_REVIEW", "DONE", "BLOCKED", "DEFERRED"}

CLAIMABLE_TASK_STATUSES = {"TODO", "IN_PROGRESS", "IN_REVIEW"}

VALID_PROGRESS_ACTIONS = {
    "bootstrap",
    "implement",
    "review_pass",
    "review_reject",
    "review_fix",
    "plan_update",
    "blocked",
}

REQUIRED_PROGRESS_KEYS = {
    "ts",
    "node",
    "epoch",
    "task_id",
    "action",
    "commit",
    "verify_exit",
    "summary",
}

DEFAULT_CONFIG: dict[str, Any] = config_policy.DEFAULT_CONFIG

VALID_PROJECT_MODES = config_policy.VALID_PROJECT_MODES

VALID_SOURCE_DISPOSITIONS = config_policy.VALID_SOURCE_DISPOSITIONS

VALID_WRITEBACK_STATES = config_policy.VALID_WRITEBACK_STATES

VALID_DELIVERY_STATES = config_policy.VALID_DELIVERY_STATES

def load_config(repo_root: Path) -> dict[str, Any]:
    return config_policy.load_config(repo_root)

def _strip_inline_comment(raw: str) -> str:
    """Strip unquoted YAML `# ...` inline comments while preserving `#` inside quotes."""
    in_single = False
    in_double = False
    for idx, ch in enumerate(raw):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or raw[idx - 1].isspace():
                return raw[:idx].rstrip()
    return raw.strip()

def _split_inline_list(inner: str) -> list[str]:
    """Split a YAML inline list body on commas outside quotes."""
    parts: list[str] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    for ch in inner:
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
        elif ch == "," and not in_single and not in_double:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return parts

def _parse_scalar(raw: str) -> Any:
    val = _strip_inline_comment(raw)
    if not val:
        return ""
    if (val.startswith('"') and val.endswith('"')) or (
        val.startswith("'") and val.endswith("'")
    ):
        return val[1:-1]
    if val == "[]":
        return []
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in _split_inline_list(inner)]
    if val.lower() == "true":
        return True
    if val.lower() == "false":
        return False
    if val.lower() in {"null", "none", "~"}:
        return None
    if re.fullmatch(r"-?\d+", val):
        return int(val)
    return val

def parse_tasks_yaml(text: str) -> dict[str, Any]:
    """Stdlib-only parser for AutoDev TASKS.yaml schema (no PyYAML required).

    Supports standard YAML indentation variants (0/2/4-space task items and
    same-indent or deeper-indent block sequences under task keys).
    """
    data: dict[str, Any] = {"tasks": []}
    current_task: dict[str, Any] | None = None
    current_list_key: str | None = None
    current_list_dict: dict[str, Any] | None = None
    in_tasks = False
    item_indent: int | None = None
    key_indent: int | None = None

    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        stripped = raw_line.strip()

        if indent == 0 and not (in_tasks and stripped.startswith("- ")):
            current_task = None
            current_list_key = None
            current_list_dict = None
            item_indent = None
            key_indent = None
            if _strip_inline_comment(stripped) == "tasks:":
                in_tasks = True
                continue
            in_tasks = False
            if ":" in stripped:
                k, v = stripped.split(":", 1)
                data[k.strip()] = _parse_scalar(v)
            continue

        if not in_tasks:
            continue

        # Block list item belonging to current_list_key (allows same-indent or deeper `- ` under key)
        if (
            current_task is not None
            and current_list_key is not None
            and key_indent is not None
            and indent >= key_indent
            and stripped.startswith("- ")
        ):
            lst = current_task.setdefault(current_list_key, [])
            if isinstance(lst, list):
                item_raw = stripped[2:].strip()
                if (
                    not item_raw.startswith(('"', "'"))
                    and re.match(r"^[A-Za-z_][A-Za-z0-9_]*\s*:\s*", item_raw)
                    and (": " in item_raw or item_raw.endswith(":"))
                ):
                    dk, dv = item_raw.split(":", 1)
                    current_list_dict = {dk.strip(): _parse_scalar(dv)}
                    lst.append(current_list_dict)
                else:
                    current_list_dict = None
                    lst.append(_parse_scalar(stripped[2:]))
            continue

        # Continuation fields for a dict item inside a block list (e.g. artifact_deps)
        if (
            current_task is not None
            and current_list_key is not None
            and current_list_dict is not None
            and key_indent is not None
            and indent > key_indent
            and ":" in stripped
            and not stripped.startswith("- ")
        ):
            dk, dv = stripped.split(":", 1)
            current_list_dict[dk.strip()] = _parse_scalar(dv)
            continue

        # New task item (`- id: ...` or `- <any_key>: ...`)
        if stripped.startswith("- ") and (item_indent is None or indent == item_indent):
            item_indent = indent
            key_indent = indent + 2
            current_task = {}
            data["tasks"].append(current_task)
            current_list_key = None
            current_list_dict = None
            rest = stripped[2:].strip()
            if ":" in rest:
                k, v = rest.split(":", 1)
                key = k.strip()
                val_str = _strip_inline_comment(v)
                if val_str == "":
                    current_task[key] = []
                    current_list_key = key
                else:
                    current_task[key] = _parse_scalar(val_str)
            continue

        if current_task is None:
            continue

        if (
            item_indent is not None
            and indent > item_indent
            and ":" in stripped
            and not stripped.startswith("- ")
        ):
            if key_indent is None or indent < key_indent:
                key_indent = indent
            if indent == key_indent:
                current_list_dict = None
                k, v = stripped.split(":", 1)
                key = k.strip()
                val_str = _strip_inline_comment(v)
                if val_str == "":
                    current_task[key] = []
                    current_list_key = key
                else:
                    current_task[key] = _parse_scalar(val_str)
                    current_list_key = None

    return data

def _parse_iso_utc(raw: str) -> datetime | None:
    if not raw or not raw.strip():
        return None
    normalized = raw.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)

def _format_iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

def _parse_capabilities(raw: str) -> set[str]:
    return {item.strip() for item in raw.split(",") if item.strip()}

def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Convert a POSIX path glob (supporting `**/` zero-or-more dirs, `*`, `?`) to regex."""
    i = 0
    n = len(pattern)
    out: list[str] = ["^"]
    while i < n:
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

def _matches_glob(path_posix: str, pattern: str) -> bool:
    norm = re.sub(r"^(?:\./)+", "", pattern.strip())
    if not norm:
        return False
    if norm.endswith("/"):
        return path_posix.startswith(norm)
    if path_posix == norm:
        return True
    return bool(_glob_to_regex(norm).match(path_posix))

def _is_protected_doc(path_posix: str, protected_docs: list[str]) -> bool:
    return any(_matches_glob(path_posix, entry) for entry in protected_docs)

def _is_doc_only_path(
    path_posix: str,
    protected_docs: list[str],
    doc_only_globs: list[str] | None = None,
) -> bool:
    """Allow non-protected Markdown files matching configured `doc_only_globs` outside `.agents/`."""
    if _is_protected_doc(path_posix, protected_docs):
        return False
    if path_posix.startswith(".agents/"):
        return False
    if not path_posix.endswith(".md"):
        return False
    globs = doc_only_globs if doc_only_globs is not None else DEFAULT_CONFIG["protocol"]["doc_only_globs"]
    return any(_matches_glob(path_posix, g) for g in globs)

_BASELINE_SCOPABLE_PATHS = {".agents/current/GOAL.md", ".agents/current/ACCEPTANCE.json"}
_BASELINE_SCOPABLE_NAMES = {"GOAL.md", "ACCEPTANCE.json"}


def _is_baseline_scopable_path(path_posix: str) -> bool:
    if path_posix in _BASELINE_SCOPABLE_PATHS:
        return True
    parts = path_posix.split("/")
    return (
        len(parts) == 4
        and parts[0] == ".agents"
        and parts[1] == "goals"
        and bool(parts[2])
        and parts[2] not in {".", ".."}
        and parts[3] in _BASELINE_SCOPABLE_NAMES
    )


def _path_in_scope(
    path_posix: str,
    scope_entries: list[str],
    state_prefix: str,
    protected_docs: list[str],
) -> bool:
    if _is_baseline_scopable_path(path_posix) and path_posix in scope_entries:
        return True
    if _is_protected_doc(path_posix, protected_docs):
        return False
    if (
        path_posix in {".agents/lock.json", coordination.COORDINATION_REL}
        or path_posix.startswith(state_prefix)
        or path_posix.startswith(".agents/current/")
        or path_posix.startswith(f"{coordination.GOALS_DIR_REL}/")
    ):
        return True
    for entry in scope_entries:
        if _matches_glob(path_posix, entry):
            return True
    return False

def _current_branch(repo_root: Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0:
            name = proc.stdout.strip()
            return name if name and name != "HEAD" else None
    except OSError:
        pass
    return None

def _current_head_sha(repo_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except OSError:
        pass
    return ""

def _branch_exists(repo_root: Path, branch: str) -> bool:
    for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
        proc = subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", ref],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0:
            return True
    return False

def check_integration_branch(repo_root: Path) -> tuple[bool, str | None, str]:
    current = _current_branch(repo_root)
    full_cfg = load_config(repo_root)
    patterns = config_policy.get_integration_branch_patterns(full_cfg)

    # On-demand Goal branch pattern match (`dev/goal/<goal_id>`) binds directly to this
    # worktree's concrete HEAD branch without consulting worktree-shared `git config --local`.
    env_branch = str(os.environ.get("FORGE_INTEGRATION_BRANCH") or "").strip()
    if env_branch:
        if current is None or current == env_branch:
            return True, current, env_branch
        if _branch_exists(repo_root, env_branch):
            return False, current, env_branch
        return True, current, env_branch

    if current is not None:
        gid = config_policy.extract_goal_id_from_branch(current, patterns)
        if gid:
            return True, current, current
        # Reject malformed multi-segment `dev/goal/a/b` explicitly
        for pat in patterns:
            if pat.endswith("/*") and current.startswith(pat[:-1]):
                return False, current, pat

    local_override, _local_src = config_policy.get_local_integration_branch_override(
        repo_root, env_branch=""
    )
    if local_override:
        if current is None or current == local_override:
            return True, current, local_override
        if _branch_exists(repo_root, local_override):
            return False, current, local_override
        return True, current, local_override

    allowed = config_policy.get_allowed_integration_branches(full_cfg)
    primary = allowed[0] if allowed else str(full_cfg.get("integration_branch") or "dev/auto-dev").strip()
    if current is None or not allowed:
        return True, current, primary
    if current in allowed:
        return True, current, current
    if any(_branch_exists(repo_root, br) for br in allowed):
        expected_label = primary if len(allowed) == 1 else ", ".join(allowed)
        return False, current, expected_label
    return True, current, primary

def _task_readiness(
    task: dict[str, Any], done_ids: set[str], capabilities: set[str]
) -> tuple[bool, str]:
    dependencies_met = all(dep in done_ids for dep in (task.get("depends_on") or []))
    capability = str(task.get("node_requirement") or "").strip()
    return dependencies_met, capability if capability and capability not in capabilities else ""

def _resolve_goal_dir(repo_root: Path, goal_id: str | None = None) -> Path:
    return state_store.resolve_goal_dir(repo_root, goal_id=goal_id)

def _resolve_goal_rel(repo_root: Path, goal_id: str | None = None) -> str:
    return state_store.resolve_goal_rel(repo_root, goal_id=goal_id)

def _has_lock_state(repo_root: Path) -> bool:
    return state_store.has_lock_state(repo_root)

def _load_lock_state(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any], bool]:
    return state_store.load_lock_state(repo_root, goal_id=goal_id, now=now)

def _write_lock_state(
    repo_root: Path,
    lock_payload: dict[str, Any],
    *,
    goal_id: str | None = None,
) -> None:
    state_store.save_lock_state(repo_root, lock_payload, goal_id=goal_id)

def compute_next(
    repo_root: Path,
    *,
    capabilities: set[str],
    now: datetime | None = None,
    allow_any_branch: bool = False,
) -> dict[str, Any]:
    if not allow_any_branch:
        ok_branch, cur_branch, exp_branch = check_integration_branch(repo_root)
        if not ok_branch:
            return {
                "decision": "WRONG_BRANCH",
                "current_branch": cur_branch,
                "expected_branch": exp_branch,
                "reason": (
                    f"Currently on '{cur_branch}' instead of integration branch '{exp_branch}'. "
                    f"Run: git fetch origin {exp_branch} && git checkout {exp_branch} && git pull --ff-only"
                ),
            }
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    goal_dir = _resolve_goal_dir(repo_root)
    tasks_path = goal_dir / "TASKS.yaml"

    if not _has_lock_state(repo_root):
        return {"decision": "ERROR", "reason": "Missing .agents/lock.json"}
    if coordination.is_unified_state(repo_root):
        _coord_next = coordination.load_coordination(repo_root)
        _cur_gids = coordination.state_store.list_current_goal_ids(_coord_next)
        if len(_cur_gids) > 1:
            return {
                "decision": "HALT",
                "reason": f"MULTIPLE_CURRENT_GOALS: branch has concurrent current goals {_cur_gids}; resolve before dispatching.",
                "current_goals": _cur_gids,
            }
        if not _cur_gids:
            _paused = sorted(
                g for g, e in (_coord_next.get("active_goals") or {}).items()
                if isinstance(e, dict) and str(e.get("status", "")).strip().upper() == "PAUSED"
            )
            return {
                "decision": "IDLE",
                "reason": (
                    f"No ACTIVE goal on this branch (PAUSED goals {_paused} are frozen and require explicit resume)."
                    if _paused
                    else "No ACTIVE goal on this branch."
                ),
                "paused_goals": _paused,
            }
        _only_gid = _cur_gids[0]
        _only_status = str(((_coord_next.get("active_goals") or {}).get(_only_gid) or {}).get("status", "")).strip().upper()
        if _only_status in {"ACCEPTED", "COMPLETED"}:
            return {
                "decision": "SKIP",
                "goal_id": _only_gid,
                "goal_status": _only_status,
                "reason": f"Current Goal {_only_gid!r} is {_only_status}; complete delivery/archival before starting new work.",
            }
    lock, is_unified = _load_lock_state(repo_root, now=now_utc)
    status = str(lock.get("status", ""))
    epoch = int(lock.get("fencing_token", 0))
    max_conc = int(lock.get("max_concurrency", 1) or 1) if is_unified else 1
    active_lease_count = int(lock.get("active_lease_count", 0) or 0) if is_unified else 0

    if status in {"completed", "halted"}:
        return {
            "decision": "SKIP",
            "reason": f"Goal terminated ({status}, epoch {epoch})",
            "lock_status": status,
            "epoch": epoch,
        }

    expire_dt = _parse_iso_utc(str(lock.get("expire_at", "")))
    is_expired = expire_dt is None or now_utc >= expire_dt

    if status == "releasing" and not is_expired:
        return {
            "decision": "SKIP",
            "reason": (
                f"Active lease held by {lock.get('owner', '')} on {lock.get('task_id', '')} "
                f"({status}, epoch {epoch}, until {lock.get('expire_at', '')})"
            ),
            "lock_status": status,
            "epoch": epoch,
        }

    if status == "locked" and not is_expired and (not is_unified or active_lease_count >= max_conc):
        return {
            "decision": "SKIP",
            "reason": (
                f"Active lease held by {lock.get('owner', '')} on {lock.get('task_id', '')} "
                f"({status}, epoch {epoch}, until {lock.get('expire_at', '')})"
            ),
            "lock_status": status,
            "epoch": epoch,
        }

    if status == "releasing" and is_expired:
        return {
            "decision": "RECOVER_RELEASE",
            "reason": f"Expired releasing lease (epoch {epoch}); check release PR and default-branch CI",
            "lock_status": status,
            "epoch": epoch,
        }

    if not tasks_path.is_file():
        return {"decision": "ERROR", "reason": f"Missing {_resolve_goal_rel(repo_root)}/TASKS.yaml"}

    parsed = parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    tasks: list[dict[str, Any]] = parsed.get("tasks", [])
    done_ids = {t["id"] for t in tasks if t.get("status") in {"DONE", "DEFERRED"}}

    expired_takeover_task: str | None = None
    if status == "locked" and is_expired:
        prev_tid = str(lock.get("task_id", "")).strip()
        if prev_tid and prev_tid != "acquiring":
            expired_takeover_task = prev_tid

    remaining = [t for t in tasks if t.get("status") not in {"DONE", "DEFERRED"}]
    if not remaining:
        release_errors = _PROTO._release_task_errors(repo_root, parsed)
        if release_errors:
            return {
                "decision": "BLOCKED_ALL",
                "reason": f"All tasks DONE, but Goal is NOT achieved: {release_errors[0]}",
                "epoch": epoch,
            }
        return {
            "decision": "READY_TO_RELEASE",
            "reason": "All tasks DONE/DEFERRED",
            "epoch": epoch,
        }

    # Priority 1: IN_REVIEW (independent cross-round review)
    review_candidates: list[dict[str, Any]] = []
    # Priority 2: Crashed IN_PROGRESS or rejected TODO (review_rounds > 0) with deps satisfied
    # Priority 3: Regular TODO with deps satisfied
    ready_todos: list[dict[str, Any]] = []
    capability_blocked: list[dict[str, Any]] = []
    coord_doc = coordination.load_coordination(repo_root) if is_unified else {}
    resolved_gid = str(parsed.get("goal_id") or lock.get("goal_id") or "").strip()
    active_leased_tids: set[str] = set()
    if is_unified:
        for uk, lobj in (coord_doc.get("leases") or {}).items():
            if isinstance(lobj, dict) and coordination._is_lease_active(lobj, now_utc):
                ltid = str(lobj.get("task_id") or (uk.split("/", 1)[1] if "/" in uk else uk)).strip()
                if ltid:
                    active_leased_tids.add(ltid)
    for t in tasks:
        if t.get("status") not in CLAIMABLE_TASK_STATUSES:
            continue
        if is_unified and str(t.get("id") or "").strip() in active_leased_tids:
            continue
        dependencies_met, missing_capability = _task_readiness(t, done_ids, capabilities)
        if not dependencies_met:
            continue
        if is_unified:
            art_ok, _, _ = coordination.check_artifact_deps_ready(coord_doc, resolved_gid, t)
            if not art_ok:
                continue
        if missing_capability:
            capability_blocked.append(t)
            continue
        if t.get("status") == "IN_REVIEW":
            review_candidates.append(t)
        else:
            ready_todos.append(t)

    ready_todos.sort(
        key=lambda t: (
            0
            if (t.get("status") == "IN_PROGRESS" or int(t.get("review_rounds", 0)) > 0)
            else 1
        )
    )

    target: dict[str, Any] | None = None
    mode = ""
    if review_candidates:
        target = review_candidates[0]
        mode = "REVIEW"
    elif ready_todos:
        target = ready_todos[0]
        mode = (
            "REWORK"
            if (target.get("status") == "IN_PROGRESS" or int(target.get("review_rounds", 0)) > 0)
            else "IMPLEMENT"
        )
    elif capability_blocked:
        blocked_ids = [t["id"] for t in capability_blocked]
        return {
            "decision": "SKIP_CAPABILITY",
            "reason": f"Remaining ready tasks require local capabilities: {', '.join(blocked_ids)}",
            "blocked_task_ids": blocked_ids,
            "epoch": epoch,
        }
    else:
        return {
            "decision": "BLOCKED_ALL",
            "reason": "No executable TODO, IN_PROGRESS, or IN_REVIEW tasks remaining",
            "epoch": epoch,
        }

    return {
        "decision": "CLAIM",
        "mode": mode,
        "task_id": target["id"],
        "title": target.get("title", ""),
        "status": target.get("status", ""),
        "context_files": target.get("context_files", []),
        "write_scope": target.get("write_scope", []),
        "verify_cmd": target.get("verify_cmd", ""),
        "epoch": epoch,
        "next_epoch": epoch + 1,
        "expired_takeover_task": expired_takeover_task,
    }

def _bump_task_fail_count_in_yaml(tasks_path: Path, task_id: str, max_fail: int) -> tuple[int, bool]:
    """Increment fail_count for `task_id` regardless of field order or missing fail_count; set BLOCKED if >= max_fail."""
    lines = tasks_path.read_text(encoding="utf-8").splitlines()
    in_tasks = False
    item_indent: int | None = None
    block_starts: list[int] = []

    for idx, raw_line in enumerate(lines):
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        stripped = raw_line.strip()
        if indent == 0 and not (in_tasks and stripped.startswith("- ")):
            if _strip_inline_comment(stripped) == "tasks:":
                in_tasks = True
                continue
            if in_tasks:
                break
            continue
        if in_tasks and stripped.startswith("- "):
            if item_indent is None:
                item_indent = indent
            if indent == item_indent:
                block_starts.append(idx)

    if not block_starts or item_indent is None:
        return 0, False

    key_indent = item_indent + 2
    target_range: tuple[int, int] | None = None
    for b_idx, start in enumerate(block_starts):
        end = block_starts[b_idx + 1] if b_idx + 1 < len(block_starts) else len(lines)
        for idx in range(start, end):
            line = lines[idx]
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            indent = len(line) - len(line.lstrip(" "))
            stripped = line.strip()
            if idx == start and stripped.startswith("- "):
                rest = stripped[2:].strip()
                if rest.startswith("id:"):
                    if str(_parse_scalar(rest.split(":", 1)[1])) == task_id:
                        target_range = (start, end)
                        break
            elif indent == key_indent and stripped.startswith("id:"):
                if str(_parse_scalar(stripped.split(":", 1)[1])) == task_id:
                    target_range = (start, end)
                    break
        if target_range is not None:
            break

    if target_range is None:
        return 0, False

    block_start, block_end = target_range
    status_idx: int | None = None
    status_prefix = " " * key_indent
    fail_idx: int | None = None
    fail_prefix = " " * key_indent
    last_content_idx = block_start

    for idx in range(block_start, block_end):
        line = lines[idx]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        last_content_idx = idx
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()
        if idx == block_start and stripped.startswith("- "):
            rest = stripped[2:].strip()
            if rest.startswith("status:"):
                status_idx = idx
                status_prefix = " " * item_indent + "- "
            elif rest.startswith("fail_count:"):
                fail_idx = idx
                fail_prefix = " " * item_indent + "- "
        elif indent == key_indent and not stripped.startswith("- "):
            if stripped.startswith("status:"):
                status_idx = idx
                status_prefix = " " * key_indent
            elif stripped.startswith("fail_count:"):
                fail_idx = idx
                fail_prefix = " " * key_indent

    if fail_idx is not None:
        old_val = int(_parse_scalar(lines[fail_idx].split(":", 1)[1]))
        new_fail = old_val + 1
        lines[fail_idx] = f"{fail_prefix}fail_count: {new_fail}"
    else:
        new_fail = 1
        lines.insert(last_content_idx + 1, f"{' ' * key_indent}fail_count: {new_fail}")

    became_blocked = False
    if new_fail >= max_fail and status_idx is not None:
        lines[status_idx] = f"{status_prefix}status: BLOCKED"
        became_blocked = True

    tasks_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return new_fail, became_blocked

def cmd_lock(
    repo_root: Path,
    *,
    owner: str,
    task_id: str | None,
    capabilities: set[str],
    expected_epoch: int | None = None,
    now: datetime | None = None,
    write_commit_msg: Path | None = None,
) -> int:
    cfg = load_config(repo_root)["protocol"]
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    policy = _PROTO._load_project_policy(repo_root)
    if policy["explicit_stop"] or policy["authorization_revoked"]:
        why = "explicit_stop" if policy["explicit_stop"] else "authorization_revoked"
        print(
            f"[proto] Cannot lock: STOP_REVOKED ({why}) — "
            "project operation is stopped; clear explicit_stop/authorization_revoked before claiming tasks."
        )
        return 1
    if expected_epoch is not None:
        lock_view, _ = _load_lock_state(repo_root, now=now_utc)
        actual_epoch = int(lock_view.get("fencing_token", 0) or 0) if lock_view else 0
        if actual_epoch != expected_epoch:
            print(
                f"[proto] STALE_DISPATCH: expected epoch {expected_epoch}, actual {actual_epoch}; "
                "discard stale dispatch and re-run proto.py dispatch."
            )
            return 3
    plan = compute_next(repo_root, capabilities=capabilities, now=now_utc)
    if expected_epoch is not None and task_id is not None:
        if plan["decision"] != "CLAIM" or str(plan.get("task_id") or "") != task_id.strip():
            print(
                f"[proto] STALE_DISPATCH: expected claimable task {task_id!r}, "
                f"actual decision={plan['decision']} task={plan.get('task_id') or '-'}; "
                "discard stale dispatch and re-run proto.py dispatch."
            )
            return 3
    if plan["decision"] != "CLAIM":
        print(f"[proto] Cannot lock: {plan['decision']} — {plan.get('reason', '')}")
        return 1

    goal_dir = _resolve_goal_dir(repo_root)
    tasks_path = goal_dir / "TASKS.yaml"
    # Bump expired task BEFORE choosing final target so we never lock a newly BLOCKED task.
    expired_tid = plan.get("expired_takeover_task")
    if expired_tid:
        prev_next_epoch = int(plan["next_epoch"])
        new_fail, blocked = _bump_task_fail_count_in_yaml(
            tasks_path,
            expired_tid,
            int(cfg["max_fail_count"]),
        )
        print(
            f"[proto] Expired lease takeover: {expired_tid} "
            f"fail_count -> {new_fail}" + (" (BLOCKED)" if blocked else "")
        )
        plan = compute_next(repo_root, capabilities=capabilities, now=now_utc)
        if plan["decision"] != "CLAIM":
            # Release the expired lock cleanly with monotonic fencing_token so the
            # caller can commit/push the BLOCKED transition without leaving a stuck lease.
            unlocked = {
                "schema_version": 2,
                "status": "unlocked",
                "owner": "",
                "task_id": "",
                "fencing_token": prev_next_epoch,
                "acquired_at": "",
                "heartbeat_at": "",
                "expire_at": "",
            }
            _write_lock_state(repo_root, unlocked)
            if write_commit_msg is not None:
                write_commit_msg.parent.mkdir(parents=True, exist_ok=True)
                write_commit_msg.write_text(
                    f"chore: release expired lease and block {expired_tid} epoch {prev_next_epoch}\n",
                    encoding="utf-8",
                )
            print(
                f"[proto] After takeover, cannot lock: {plan['decision']} — {plan.get('reason', '')}. "
                f"Released expired lock at epoch {prev_next_epoch}; commit & push TASKS.yaml + lock.json."
            )
            return 2

    target_id = (task_id or plan["task_id"]).strip()
    if not target_id or target_id == "acquiring":
        print("[proto] FAIL: Refusing to acquire lock without concrete task_id.")
        return 1

    # Validate explicit --task-id against TASKS.yaml so callers cannot lock DONE/BLOCKED/unknown IDs.
    if task_id is not None:
        parsed = parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
        task_map = {str(t.get("id", "")).strip(): t for t in parsed.get("tasks", [])}
        if target_id not in task_map:
            print(f"[proto] FAIL: Unknown task_id {target_id!r} not found in TASKS.yaml.")
            return 1
        target_status = str(task_map[target_id].get("status", ""))
        if target_status not in CLAIMABLE_TASK_STATUSES:
            print(
                f"[proto] FAIL: Task {target_id!r} has status {target_status!r} and is not claimable."
            )
            return 1
        done_ids = {
            tid for tid, task in task_map.items() if task.get("status") in {"DONE", "DEFERRED"}
        }
        dependencies_met, missing_capability = _task_readiness(task_map[target_id], done_ids, capabilities)
        if not dependencies_met or missing_capability:
            reason = f"missing capability {missing_capability}" if dependencies_met else "unfinished dependencies"
            print(f"[proto] FAIL: Task {target_id!r} is not ready: {reason}.")
            return 1

    expire_utc = now_utc + timedelta(minutes=int(cfg["lease_minutes"]))
    lock_payload: dict[str, Any] = {
        "schema_version": 2,
        "status": "locked",
        "owner": owner,
        "task_id": target_id,
        "fencing_token": int(plan["next_epoch"]),
        "acquired_at": _format_iso_utc(now_utc),
        "heartbeat_at": _format_iso_utc(now_utc),
        "expire_at": _format_iso_utc(expire_utc),
    }
    head_sha = _current_head_sha(repo_root)
    if head_sha:
        lock_payload["base_sha"] = head_sha

    _write_lock_state(repo_root, lock_payload)
    if write_commit_msg is not None:
        write_commit_msg.parent.mkdir(parents=True, exist_ok=True)
        mode_tag = str(plan.get("mode", "CLAIM")).lower()
        msg = f"chore: lock {owner} claim {target_id} {mode_tag} epoch {lock_payload['fencing_token']}\n"
        write_commit_msg.write_text(msg, encoding="utf-8")
    print(
        f"[proto] Locked {target_id} for {owner} "
        f"(epoch {lock_payload['fencing_token']}, until {lock_payload['expire_at']})."
    )
    return 0

compute_product_tree_digest = auto_exec.compute_product_tree_digest

compute_verify_receipt_digest = auto_exec.compute_verify_receipt_digest

def _product_tree_digest_at_ref(repo_root: Path, ref: str) -> str:
    return compute_product_tree_digest(repo_root, ref=ref)

def validate_verify_receipt(
    repo_root: Path,
    task_id: str,
    task_obj: dict[str, Any],
    *,
    goal_id: str = "",
    goal_rel: str | None = None,
    check_digest: bool = True,
    ref: str | None = None,
    receipt_ref: str | None = None,
    expected_fencing_token: int | None = None,
    expected_owner: str | None = None,
    require_head_ancestor_of: str | None = None,
    require_head_descendant_of: str | None = None,
) -> list[str]:
    if goal_rel is None and not coordination.is_unified_state(repo_root):
        return auto_exec.validate_verify_receipt(
            repo_root,
            task_id,
            task_obj,
            goal_id=goal_id,
            check_digest=check_digest,
            ref=ref,
            receipt_ref=receipt_ref,
            expected_fencing_token=expected_fencing_token,
            expected_owner=expected_owner,
            require_head_ancestor_of=require_head_ancestor_of,
            require_head_descendant_of=require_head_descendant_of,
        )
    tid = str(task_id or "").strip()
    expected_cmd = str(task_obj.get("verify_cmd") or "").strip()
    if not expected_cmd:
        return []
    effective_goal_rel = (goal_rel or _resolve_goal_rel(repo_root, goal_id=goal_id or None)).rstrip("/")
    rel_receipt = f"{effective_goal_rel}/evidence/verify-{tid}.json"
    _eff_gid_inv = str(goal_id or "").strip() or Path(effective_goal_rel).name
    if _eff_gid_inv:
        import hashlib as _hl_inv
        from . import intent_control as _ic_inv

        _r_sha = ""
        _r_abs = repo_root / rel_receipt
        if _r_abs.is_file():
            try:
                _r_sha = _hl_inv.sha256(_r_abs.read_bytes()).hexdigest()
            except OSError:
                _r_sha = ""
        _ok_inv, _err_inv = _ic_inv.check_invalidated_evidence(
            repo_root, _eff_gid_inv, artifact_rel=rel_receipt, artifact_sha256=_r_sha
        )
        if not _ok_inv:
            return [_err_inv]
    effective_receipt_ref = ref if receipt_ref is None else receipt_ref
    if effective_receipt_ref is not None and str(effective_receipt_ref).strip().upper() != "WORKTREE":
        rref = str(effective_receipt_ref).strip()
        show_proc = subprocess.run(
            ["git", "show", f"{rref}:{rel_receipt}"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if show_proc.returncode != 0:
            py_cmd = verify_signals.default_python_cmd()
            proto_cmd = config_policy.resolve_runtime_command(repo_root, "proto", py_cmd)
            return [
                f"verify-proof: missing execution receipt {rel_receipt} at ref {rref[:12]} "
                f"(run `{proto_cmd} run-verify --task-id {tid}`)"
            ]
        raw_text = show_proc.stdout.decode("utf-8", errors="replace")
    else:
        receipt_path = repo_root / rel_receipt
        if receipt_path.is_symlink() or not receipt_path.is_file():
            py_cmd = verify_signals.default_python_cmd()
            proto_cmd = config_policy.resolve_runtime_command(repo_root, "proto", py_cmd)
            return [
                f"verify-proof: missing execution receipt {rel_receipt} "
                f"(run `{proto_cmd} run-verify --task-id {tid}`)"
            ]
        try:
            raw_text = receipt_path.read_text(encoding="utf-8")
        except OSError as exc:
            return [f"verify-proof: unable to read verify-{tid}.json ({exc})"]

    try:
        receipt = json.loads(raw_text)
    except ValueError as exc:
        return [f"verify-proof: invalid JSON in verify-{tid}.json ({exc})"]
    if not isinstance(receipt, dict) or type(receipt.get("schema_version")) is not int or receipt.get("schema_version") != 1:
        return [f"verify-proof: verify-{tid}.json must be a schema_version 1 JSON object"]

    errors: list[str] = []
    exec_source = receipt.get("execution_source")
    if not isinstance(exec_source, str) or exec_source not in auto_exec.TRUSTED_VERIFY_EXECUTION_SOURCES:
        errors.append(
            f"verify-proof: untrusted or missing execution_source {exec_source!r} in verify-{tid}.json"
        )
    rec_goal_id = str(receipt.get("goal_id") or "").strip()
    if not rec_goal_id:
        errors.append(f"verify-proof: missing or empty goal_id in verify-{tid}.json")
    elif goal_id and rec_goal_id != goal_id:
        errors.append(f"verify-proof: receipt goal_id {rec_goal_id!r} != {goal_id!r}")
    if str(receipt.get("task_id") or "").strip() != tid:
        errors.append(f"verify-proof: receipt task_id {receipt.get('task_id')!r} != {tid!r}")
    recorded_cmd = str(receipt.get("verify_cmd") or "").strip()
    if recorded_cmd != expected_cmd:
        errors.append(
            f"verify-proof: verify_cmd mismatch for {tid} (got {recorded_cmd!r}, expected {expected_cmd!r})"
        )
    exit_code = receipt.get("exit_code")
    if type(exit_code) is not int or exit_code != 0:
        errors.append(f"verify-proof: verify_cmd for {tid} did not pass (exit_code={exit_code!r})")
    expected_sha = compute_verify_receipt_digest(receipt)
    if str(receipt.get("receipt_sha256") or "").strip() != expected_sha:
        errors.append(f"verify-proof: receipt_sha256 integrity mismatch in verify-{tid}.json")
    is_reused_receipt = bool(str(receipt.get("reused_from_task") or "").strip())
    if expected_fencing_token is not None:
        if is_reused_receipt and "reused_fencing_token" in receipt:
            rec_tok = receipt.get("reused_fencing_token")
        else:
            rec_tok = receipt.get("fencing_token")
        if type(rec_tok) is not int or rec_tok != expected_fencing_token:
            errors.append(
                f"verify-proof: fencing_token mismatch in verify-{tid}.json "
                f"(got {rec_tok!r}, expected {expected_fencing_token})"
            )
    if expected_owner is not None:
        if is_reused_receipt and "reused_by" in receipt:
            rec_owner = str(receipt.get("reused_by") or "").strip()
        else:
            rec_owner = str(receipt.get("owner") or "").strip()
        if rec_owner != str(expected_owner).strip():
            errors.append(
                f"verify-proof: owner mismatch in verify-{tid}.json "
                f"(got {rec_owner!r}, expected {expected_owner!r})"
            )
    head_sha = receipt.get("head_sha")
    head_sha_valid = isinstance(head_sha, str) and bool(re.fullmatch(r"[0-9a-f]{40}", head_sha))
    if not head_sha_valid:
        errors.append(f"verify-proof: invalid 40-hex head_sha {head_sha!r} in verify-{tid}.json")
    if require_head_ancestor_of and head_sha_valid:
        anc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", head_sha, str(require_head_ancestor_of).strip()],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if anc.returncode != 0:
            errors.append(
                f"verify-proof: receipt head_sha {head_sha[:12]} is not an ancestor of {str(require_head_ancestor_of)[:12]}"
            )
    if require_head_descendant_of and head_sha_valid:
        desc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", str(require_head_descendant_of).strip(), head_sha],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if desc.returncode != 0:
            errors.append(
                f"verify-proof: candidate {str(require_head_descendant_of)[:12]} is not an ancestor of receipt head_sha {head_sha[:12]}"
            )
    if check_digest:
        actual_tree = compute_product_tree_digest(repo_root, ref=ref)
        rec_tree = str(receipt.get("product_tree_digest") or "").strip()
        if rec_tree != actual_tree:
            errors.append(
                f"verify-proof: stale product_tree_digest in verify-{tid}.json "
                f"(receipt={rec_tree[:12]}, current={actual_tree[:12]})"
            )
    errors.extend(
        verify_signals.validate_receipt_signals(
            repo_root,
            receipt,
            tid,
            ref=ref,
            base_ref=require_head_descendant_of,
            goal_rel=effective_goal_rel,
        )
    )
    errors.extend(
        verify_binding.validate_receipt_binding(
            repo_root,
            receipt,
            goal_id=goal_id or _eff_gid_inv,
            task_id=tid,
            task_obj=task_obj,
            verify_cmd=expected_cmd,
            env_fingerprint=str(receipt.get("env_fingerprint") or ""),
            candidate_ref=str(ref or "") if ref and str(ref).upper() != "WORKTREE" else "",
            ref=str(ref or "") if ref and str(ref).upper() != "WORKTREE" else "",
            check_digest=check_digest,
            allow_descendant_candidate=bool(require_head_descendant_of),
        )
    )
    return errors

def cmd_run_verify(
    repo_root: Path,
    *,
    task_id: str,
    goal_id: str | None = None,
    owner: str | None = None,
    fencing_token: int | None = None,
    allow_reuse: bool = True,
    force_verify: bool = False,
    as_json: bool = False,
    now: datetime | None = None,
) -> int:
    """Execute the exact TASKS.yaml verify_cmd for task_id and write a candidate-bound receipt."""
    tid = str(task_id or "").strip()
    if not tid:
        print("[proto] FAIL: --task-id is required for run-verify.")
        return 1
    goal_dir = _resolve_goal_dir(repo_root, goal_id=goal_id)
    goal_rel = _resolve_goal_rel(repo_root, goal_id=goal_id)
    tasks_path = goal_dir / "TASKS.yaml"
    if not tasks_path.is_file():
        print(f"[proto] FAIL: Missing {goal_rel}/TASKS.yaml")
        return 1
    parsed = parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    goal_id = str(parsed.get("goal_id", "") or "").strip()
    task_obj = next((t for t in parsed.get("tasks", []) if str(t.get("id", "")).strip() == tid), None)
    if task_obj is None:
        print(f"[proto] FAIL: Unknown task_id {tid!r} not found in TASKS.yaml.")
        return 1
    verify_cmd = str(task_obj.get("verify_cmd") or "").strip()
    if not verify_cmd:
        print(f"[proto] FAIL: Task {tid!r} has an empty verify_cmd in TASKS.yaml.")
        return 1

    lock_data, _ = _load_lock_state(repo_root)
    lock_owner = str(owner).strip() if owner is not None else (str(lock_data.get("owner") or "") if isinstance(lock_data, dict) else "")
    eff_fencing_token = int(fencing_token) if fencing_token is not None else (int(lock_data.get("fencing_token", 0) or 0) if isinstance(lock_data, dict) else 0)

    ev_dir = goal_dir / "evidence"
    receipt_path = ev_dir / f"verify-{tid}.json"
    if receipt_path.is_file() and not receipt_path.is_symlink():
        try:
            prev_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            if isinstance(prev_receipt, dict) and prev_receipt.get("exit_code") != 0:
                receipt_path.unlink()
        except (OSError, ValueError):
            pass

    non_reusable_kinds = coordination.EXPERIENTIAL_OBLIGATION_KINDS | frozenset(
        {"real_environment", "live", "independent_observation", "model_behavior"}
    )
    non_reusable_envs = frozenset({"TARGET", "LIVE", "REAL", "EXTERNAL", "STAGING", "PRODUCTION"})

    def _collect_kind_tokens(obj: dict[str, Any], keys: tuple[str, ...]) -> set[str]:
        tokens: set[str] = set()
        for k in keys:
            val = obj.get(k)
            if isinstance(val, str):
                s = val.strip().lower()
                if s:
                    tokens.add(s)
            elif isinstance(val, (list, tuple, set)):
                for item in val:
                    s = str(item or "").strip().lower()
                    if s:
                        tokens.add(s)
        return tokens

    acceptance_doc: dict[str, Any] = {}
    acc_path = goal_dir / "ACCEPTANCE.json"
    if acc_path.is_file() and not acc_path.is_symlink():
        try:
            loaded_acc = json.loads(acc_path.read_text(encoding="utf-8"))
            if isinstance(loaded_acc, dict):
                acceptance_doc = loaded_acc
        except (OSError, ValueError):
            acceptance_doc = {}
    acc_obligations = acceptance_doc.get("obligations") if isinstance(acceptance_doc.get("obligations"), dict) else {}

    def _is_reuse_disqualified(check_tid: str, check_task: dict[str, Any] | None, check_cmd: str) -> bool:
        if check_task is None:
            return True
        if check_tid in {"T001", "T998", "T999"}:
            return True
        if auto_exec.is_meta_release_verify_cmd(check_tid, check_cmd) or auto_exec.is_hygiene_or_meta_verify_cmd(check_cmd):
            return True
        if (
            check_task.get("deterministic") is False
            or check_task.get("verify_deterministic") is False
            or check_task.get("reusable") is False
        ):
            return True
        if check_task.get("independent") is True:
            return True
        if str(check_task.get("node_requirement") or "").strip():
            return True
        if str(check_task.get("environment") or "").strip().upper() in non_reusable_envs:
            return True
        if _collect_kind_tokens(check_task, ("obligation_kind", "obligation_kinds", "verification_kind")) & non_reusable_kinds:
            return True
        task_clauses = {str(c).strip() for c in (check_task.get("clauses") or []) if str(c).strip()}
        if task_clauses and acc_obligations:
            for oid, ob in acc_obligations.items():
                if not isinstance(ob, dict):
                    continue
                oid_s = str(oid).strip()
                refines_s = str(ob.get("refines") or "").strip()
                if oid_s in task_clauses or (refines_s and refines_s in task_clauses):
                    if (
                        ob.get("deterministic") is False
                        or ob.get("verify_deterministic") is False
                        or ob.get("reusable") is False
                    ):
                        return True
                    if ob.get("independent") is True:
                        return True
                    if str(ob.get("node_requirement") or "").strip():
                        return True
                    if str(ob.get("environment") or "").strip().upper() in non_reusable_envs:
                        return True
                    if _collect_kind_tokens(ob, ("obligation_kind", "obligation_kinds", "kind", "verification_kind")) & non_reusable_kinds:
                        return True
        return False

    explicit_deterministic = (
        task_obj.get("verify_deterministic") is True or task_obj.get("deterministic") is True
    )
    task_map = {
        str(t.get("id", "")).strip(): t
        for t in parsed.get("tasks", [])
        if isinstance(t, dict)
    }

    sig_cfg = verify_signals.get_signal_config(repo_root)
    current_w_sha = verify_signals.compute_warning_config_sha256(
        sig_cfg["verify_warning_patterns"],
        sig_cfg["fail_on_warning_patterns"],
    )
    current_i_sha = verify_signals.compute_invariant_config_sha256(
        sig_cfg["invariant_cmds"],
        sig_cfg["high_blast_radius_globs"],
        sig_cfg["invariant_timeout_seconds"],
    )
    has_invalid_fail_regex = bool(
        verify_signals.find_invalid_regex_patterns(sig_cfg["fail_on_warning_patterns"])
    )
    lock_base_sha = str(lock_data.get("base_sha") or "").strip() if isinstance(lock_data, dict) else ""
    changed_paths = verify_signals.collect_changed_paths_for_verify(repo_root, lock_base_sha)
    blast_radius_hits = verify_signals.filter_blast_radius_paths(
        changed_paths,
        sig_cfg["high_blast_radius_globs"],
    )

    env_force = os.environ.get("FORGE_FORCE_VERIFY", "").strip().lower() in {"1", "true", "yes"}
    effective_force_verify = bool(force_verify or env_force)
    current_env_fp = auto_exec.compute_verify_env_fingerprint(repo_root)
    explicit_opt_out_reuse = (
        task_obj.get("deterministic") is False
        or task_obj.get("verify_deterministic") is False
        or task_obj.get("reusable") is False
    )
    try:
        current_binding = verify_binding.compute_verification_binding(
            repo_root,
            goal_id=goal_id,
            task_id=tid,
            verify_cmd=verify_cmd,
            task_obj=task_obj,
            env_fingerprint=current_env_fp,
        )
    except Exception:
        current_binding = {}

    # W531-C2: Same-task conservative content-addressed verification reuse.
    # Avoids driver-settle unconditionally re-running identical verify_cmd when
    # (product_tree_digest, verify_cmd, env_fingerprint) and receipt integrity all match.
    if (
        allow_reuse
        and not effective_force_verify
        and not explicit_opt_out_reuse
        and not has_invalid_fail_regex
        and receipt_path.is_file()
        and not receipt_path.is_symlink()
    ):
        try:
            same_digest = compute_product_tree_digest(repo_root)
        except ValueError:
            same_digest = ""
        if same_digest:
            try:
                prev_rec = json.loads(receipt_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                prev_rec = None
            if (
                isinstance(prev_rec, dict)
                and type(prev_rec.get("schema_version")) is int
                and prev_rec.get("schema_version") == 1
                and str(prev_rec.get("goal_id") or "").strip() == goal_id
                and str(prev_rec.get("task_id") or "").strip() == tid
                and type(prev_rec.get("exit_code")) is int
                and prev_rec.get("exit_code") == 0
                and prev_rec.get("execution_source") in auto_exec.TRUSTED_VERIFY_EXECUTION_SOURCES
                and str(prev_rec.get("verify_cmd") or "").strip() == verify_cmd
                and str(prev_rec.get("product_tree_digest") or "").strip() == same_digest
                and str(prev_rec.get("env_fingerprint") or "").strip() == current_env_fp
                and str(prev_rec.get("receipt_sha256") or "").strip() == compute_verify_receipt_digest(prev_rec)
                and prev_rec.get("warning_gate_failed") is not True
                and not verify_binding.reuse_binding_errors(
                    repo_root,
                    prev_rec,
                    goal_id=goal_id,
                    task_id=tid,
                    task_obj=task_obj,
                    verify_cmd=verify_cmd,
                    env_fingerprint=current_env_fp,
                )
                and (
                    not sig_cfg["fail_on_warning_patterns"]
                    or str(prev_rec.get("warning_config_sha256") or "").strip() == current_w_sha
                )
                and (
                    not sig_cfg["invariant_cmds"]
                    or (
                        str(prev_rec.get("invariant_config_sha256") or "").strip() == current_i_sha
                        and not (
                            (blast_radius_hits or bool(prev_rec.get("blast_radius_hits")) or tid in {"T998", "T999"})
                            and verify_signals.check_invariant_results_complete(
                                sig_cfg["invariant_cmds"], prev_rec.get("invariant_results"), tid, repo_root=repo_root
                            )
                        )
                    )
                )
            ):
                now_utc = (now or datetime.now(UTC)).astimezone(UTC)
                head_sha = _current_head_sha(repo_root)
                receipt = dict(prev_rec)
                receipt.pop("receipt_sha256", None)
                receipt["original_candidate_sha"] = str(prev_rec.get("candidate_sha") or prev_rec.get("head_sha") or "")
                receipt["head_sha"] = head_sha
                verify_binding.attach_binding_fields(receipt, current_binding or {})
                receipt["reused_at"] = _format_iso_utc(now_utc)
                receipt["reused_by"] = lock_owner
                receipt["reused_fencing_token"] = eff_fencing_token
                receipt["reused_from_task"] = tid
                receipt["reused_same_task"] = True
                receipt["reused_from_receipt"] = f"{goal_rel}/evidence/verify-{tid}.json"
                receipt["reused_from_receipt_sha256"] = str(
                    prev_rec.get("reused_from_receipt_sha256") or prev_rec.get("receipt_sha256") or ""
                )
                receipt["receipt_sha256"] = compute_verify_receipt_digest(receipt)
                receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if as_json:
                    print(json.dumps(receipt, ensure_ascii=False, indent=2))
                else:
                    print(
                        f"[proto] run-verify {tid}: PASS (reused_same_task={tid}, "
                        f"digest={same_digest[:12]}, receipt={goal_rel}/evidence/verify-{tid}.json)"
                    )
                return 0

    if (
        allow_reuse
        and not effective_force_verify
        and explicit_deterministic
        and not has_invalid_fail_regex
        and not _is_reuse_disqualified(tid, task_obj, verify_cmd)
        and ev_dir.is_dir()
    ):
        try:
            current_digest = compute_product_tree_digest(repo_root)
        except ValueError:
            current_digest = ""
        if current_digest:
            for other_path in sorted(ev_dir.glob("verify-*.json")):
                other_tid = other_path.stem[len("verify-"):]
                if other_tid == tid or other_path.is_symlink() or not other_path.is_file():
                    continue
                try:
                    other_rec = json.loads(other_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(other_rec, dict):
                    continue
                if other_rec.get("reused_from_task"):
                    continue
                if type(other_rec.get("schema_version")) is not int or other_rec.get("schema_version") != 1:
                    continue
                if str(other_rec.get("goal_id") or "").strip() != goal_id:
                    continue
                if type(other_rec.get("exit_code")) is not int or other_rec.get("exit_code") != 0:
                    continue
                if other_rec.get("execution_source") not in auto_exec.TRUSTED_VERIFY_EXECUTION_SOURCES:
                    continue
                if str(other_rec.get("verify_cmd") or "").strip() != verify_cmd:
                    continue
                if str(other_rec.get("product_tree_digest") or "").strip() != current_digest:
                    continue
                if str(other_rec.get("receipt_sha256") or "").strip() != compute_verify_receipt_digest(other_rec):
                    continue
                if verify_binding.reuse_binding_errors(
                    repo_root,
                    other_rec,
                    goal_id=goal_id,
                    task_id=other_tid,
                    task_obj=task_map.get(other_tid),
                    verify_cmd=verify_cmd,
                    env_fingerprint=current_env_fp,
                ):
                    continue
                if _is_reuse_disqualified(other_tid, task_map.get(other_tid), verify_cmd):
                    continue
                if other_rec.get("warning_gate_failed") is True:
                    continue
                if sig_cfg["fail_on_warning_patterns"] and str(other_rec.get("warning_config_sha256") or "").strip() != current_w_sha:
                    continue
                if sig_cfg["invariant_cmds"]:
                    if str(other_rec.get("invariant_config_sha256") or "").strip() != current_i_sha:
                        continue
                    if (
                        blast_radius_hits
                        or bool(other_rec.get("blast_radius_hits"))
                        or tid in {"T998", "T999"}
                    ) and verify_signals.check_invariant_results_complete(
                        sig_cfg["invariant_cmds"], other_rec.get("invariant_results"), other_tid, repo_root=repo_root
                    ):
                        continue
                now_utc = (now or datetime.now(UTC)).astimezone(UTC)
                head_sha = _current_head_sha(repo_root)
                receipt = {
                    "schema_version": 1,
                    "execution_source": "proto.run-verify",
                    "goal_id": goal_id,
                    "task_id": tid,
                    "verify_cmd": verify_cmd,
                    "exit_code": 0,
                    "head_sha": head_sha,
                    "product_tree_digest": current_digest,
                    "executed_at": str(other_rec.get("executed_at") or ""),
                    "owner": str(other_rec.get("owner") or ""),
                    "fencing_token": int(other_rec.get("fencing_token", 0) or 0),
                    "output_sha256": str(other_rec.get("output_sha256") or ""),
                    "output_truncated": bool(other_rec.get("output_truncated", False)),
                    "stdout_tail": str(other_rec.get("stdout_tail") or ""),
                    "stderr_tail": str(other_rec.get("stderr_tail") or ""),
                    "warnings_detected": list(other_rec.get("warnings_detected") or []),
                    "warnings_count": int(other_rec.get("warnings_count", 0) or 0),
                    "warning_gate_failed": bool(other_rec.get("warning_gate_failed", False)),
                    "warning_config_sha256": str(other_rec.get("warning_config_sha256") or current_w_sha),
                    "invariant_results": list(other_rec.get("invariant_results") or []),
                    "invariant_config_sha256": str(other_rec.get("invariant_config_sha256") or current_i_sha),
                    "blast_radius_hits": list(blast_radius_hits) if blast_radius_hits else list(other_rec.get("blast_radius_hits") or []),
                    "reused_at": _format_iso_utc(now_utc),
                    "reused_by": lock_owner,
                    "reused_fencing_token": eff_fencing_token,
                    "reused_from_task": other_tid,
                    "reused_from_receipt": f"{goal_rel}/evidence/verify-{other_tid}.json",
                    "reused_from_receipt_sha256": str(other_rec.get("receipt_sha256") or ""),
                    "original_head_sha": str(other_rec.get("head_sha") or ""),
                    "original_execution_source": str(other_rec.get("execution_source") or ""),
                    "original_candidate_sha": str(other_rec.get("candidate_sha") or other_rec.get("head_sha") or ""),
                    "reuse_basis": "explicit_deterministic_same_candidate",
                }
                verify_binding.attach_binding_fields(receipt, current_binding or {})
                receipt["receipt_sha256"] = compute_verify_receipt_digest(receipt)
                ev_dir.mkdir(parents=True, exist_ok=True)
                receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if as_json:
                    print(json.dumps(receipt, ensure_ascii=False, indent=2))
                else:
                    print(
                        f"[proto] run-verify {tid}: PASS (reused from {other_tid}, "
                        f"digest={current_digest[:12]}, receipt={goal_rel}/evidence/verify-{tid}.json)"
                    )
                return 0

    verify_env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    proc = verify_signals.run_shell_command(
        verify_cmd,
        cwd=repo_root,
        env=verify_env,
        capture_output=True,
    )
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    tree_digest = compute_product_tree_digest(repo_root)
    head_sha = _current_head_sha(repo_root)
    combined_out = (proc.stdout or "") + "\n---STDERR---\n" + (proc.stderr or "")
    output_sha256 = hashlib.sha256(combined_out.encode("utf-8")).hexdigest()

    stdout_raw = proc.stdout or ""
    stderr_raw = proc.stderr or ""
    warn_sig = verify_signals.scan_warnings(
        stdout_raw,
        stderr_raw,
        sig_cfg["verify_warning_patterns"],
        sig_cfg["fail_on_warning_patterns"],
    )
    effective_exit_code = int(proc.returncode)
    if effective_exit_code == 0 and warn_sig["warning_gate_failed"]:
        effective_exit_code = 1

    invariant_results: list[dict[str, Any]] = []
    if (
        effective_exit_code == 0
        and sig_cfg["invariant_cmds"]
        and (blast_radius_hits or tid in {"T998", "T999"})
    ):
        invariant_results, inv_failed = verify_signals.run_invariant_cmds(
            repo_root,
            sig_cfg["invariant_cmds"],
            sig_cfg["verify_warning_patterns"],
            sig_cfg["fail_on_warning_patterns"],
            timeout_seconds=sig_cfg["invariant_timeout_seconds"],
            env=verify_env,
        )
        if inv_failed:
            effective_exit_code = 1

    receipt = {
        "schema_version": 1,
        "execution_source": "proto.run-verify",
        "goal_id": goal_id,
        "task_id": tid,
        "verify_cmd": verify_cmd,
        "exit_code": effective_exit_code,
        "head_sha": head_sha,
        "product_tree_digest": tree_digest,
        "env_fingerprint": current_env_fp,
        "executed_at": _format_iso_utc(now_utc),
        "owner": lock_owner,
        "fencing_token": eff_fencing_token,
        "output_sha256": output_sha256,
        "output_truncated": (len(stdout_raw) > 2000 or len(stderr_raw) > 2000),
        "stdout_tail": stdout_raw[-2000:],
        "stderr_tail": stderr_raw[-2000:],
        "warnings_detected": warn_sig["warnings_detected"],
        "warnings_count": warn_sig["warnings_count"],
        "warning_gate_failed": warn_sig["warning_gate_failed"],
        "warning_config_sha256": warn_sig["warning_config_sha256"],
        "invariant_results": invariant_results,
        "invariant_config_sha256": current_i_sha,
        "blast_radius_hits": blast_radius_hits,
    }
    verify_binding.attach_binding_fields(receipt, current_binding or {})
    if warn_sig.get("invalid_fail_on_patterns"):
        receipt["invalid_fail_on_patterns"] = warn_sig["invalid_fail_on_patterns"]
    receipt["receipt_sha256"] = compute_verify_receipt_digest(receipt)
    ev_dir = goal_dir / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    receipt_path = ev_dir / f"verify-{tid}.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if as_json:
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
    else:
        status_lbl = "PASS" if effective_exit_code == 0 else "FAIL"
        print(
            f"[proto] run-verify {tid}: {status_lbl} (exit={effective_exit_code}, "
            f"digest={tree_digest[:12]}, receipt={goal_rel}/evidence/verify-{tid}.json)"
        )
    return effective_exit_code

def cmd_unlock(
    repo_root: Path,
    *,
    write_commit_msg: Path | None = None,
    require_verify_proof: bool = True,
) -> int:
    if not _has_lock_state(repo_root):
        print("[proto] FAIL: Missing .agents/lock.json")
        return 1
    lock, is_unified = _load_lock_state(repo_root)
    raw_task_id = str(lock.get("task_id", "")).strip()
    prev_task = raw_task_id or "lease"
    token = int(lock.get("fencing_token", 0))
    lock_owner = str(lock.get("owner") or "").strip()

    # Candidate-bound verify_cmd proof enforcement on completion advancement (IN_REVIEW/DONE),
    # while preserving safe unlock when the task moved to BLOCKED or stayed/returned to TODO/IN_PROGRESS.
    tasks_path = _resolve_goal_dir(repo_root) / "TASKS.yaml"
    if require_verify_proof and raw_task_id and raw_task_id != "acquiring" and tasks_path.is_file():
        parsed = parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
        goal_id = str(parsed.get("goal_id", "") or "").strip()
        task_obj = next(
            (t for t in parsed.get("tasks", []) if str(t.get("id", "")).strip() == raw_task_id),
            None,
        )
        if task_obj is not None:
            new_status = str(task_obj.get("status", "")).strip()
            verify_cmd = str(task_obj.get("verify_cmd") or "").strip()
            if (
                new_status in {"IN_REVIEW", "DONE"}
                and verify_cmd
                and not auto_exec.is_meta_release_verify_cmd(raw_task_id, verify_cmd)
            ):
                v_errs = validate_verify_receipt(
                    repo_root,
                    raw_task_id,
                    task_obj,
                    goal_id=goal_id,
                    check_digest=True,
                    expected_fencing_token=token if token > 0 else None,
                    expected_owner=lock_owner or None,
                )
                if v_errs:
                    print(f"[proto] FAIL: Cannot unlock {raw_task_id} ({new_status}) without valid verify_cmd proof:")
                    for err in v_errs:
                        print(f"  - {err}")
                    return 1

    unlocked = {
        "schema_version": 2,
        "status": "unlocked",
        "owner": "",
        "task_id": raw_task_id if is_unified else "",
        "fencing_token": token,
        "acquired_at": "",
        "heartbeat_at": "",
        "expire_at": "",
    }
    _write_lock_state(repo_root, unlocked)
    if write_commit_msg is not None:
        write_commit_msg.parent.mkdir(parents=True, exist_ok=True)
        write_commit_msg.write_text(
            f"chore: unlock {prev_task} epoch {token}\n", encoding="utf-8"
        )
    print(f"[proto] Unlocked (preserved fencing_token={unlocked['fencing_token']}).")
    return 0
