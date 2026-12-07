#!/usr/bin/env python3
"""AutoDev Protocol v7.0 — Deterministic Finite-State Machine & Guardrail CLI.

100% project-agnostic, Python 3.11+ stdlib-only (zero third-party dependencies).
Distinguishes inviolable hard invariants (blocking, exit 1) from configurable
engineering defaults and non-blocking empirical guidance (warnings):
  - status:      Show branch guard, lock state, task counts, and repo-local loop status.
  - next:        Deterministically compute lock state & next claimable task.
  - lock:        Acquire named lease (fencing_token+1, concrete validated task_id,
                 base_sha anchor) and auto-increment fail_count BEFORE selecting the
                 next task on expired takeover.
  - unlock:      Release lease while preserving monotonic fencing_token.
  - check:       Blocking validation of hard invariants (lock.json, TASKS.yaml DAG,
                 fail_count breaker, PROGRESS.jsonl) + non-blocking warnings for
                 empirical soft caps (DECISIONS.md length, review_rounds threshold).
  - verify-diff: Blocking validation of commit transitions (doc_only_globs honored,
                 no code/protected-doc straight to DONE, untracked files included,
                 base-ref write_scope check, anti-evasion split inheritance).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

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

DEFAULT_CONFIG: dict[str, Any] = {
    "protocol": {
        "lease_minutes": 45,
        "max_fail_count": 3,
        "max_review_rounds": 2,
        "max_decisions_lines": 80,
        "doc_only_globs": ["*.md", "docs/**/*.md"],
        "protected_docs": [".agents/current/GOAL.md"],
        "state_files_prefix": ".agents/current/",
    }
}


def load_config(repo_root: Path) -> dict[str, Any]:
    cfg_path = repo_root / ".agents/config.json"
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    if cfg_path.is_file():
        user_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        for k, v in user_cfg.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k].update(v)
            else:
                merged[k] = v
    return merged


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
                lst.append(_parse_scalar(stripped[2:]))
            continue

        # New task item (`- id: ...` or `- <any_key>: ...`)
        if stripped.startswith("- ") and (item_indent is None or indent == item_indent):
            item_indent = indent
            key_indent = indent + 2
            current_task = {}
            data["tasks"].append(current_task)
            current_list_key = None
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


def _path_in_scope(
    path_posix: str,
    scope_entries: list[str],
    state_prefix: str,
    protected_docs: list[str],
) -> bool:
    if _is_protected_doc(path_posix, protected_docs):
        return False
    if path_posix == ".agents/lock.json" or path_posix.startswith(state_prefix):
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
    full_cfg = load_config(repo_root)
    expected = str(full_cfg.get("integration_branch") or "dev/auto-dev").strip()
    current = _current_branch(repo_root)
    if current is None or not expected:
        return True, current, expected
    if current == expected:
        return True, current, expected
    if _branch_exists(repo_root, expected):
        return False, current, expected
    return True, current, expected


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
    lock_path = repo_root / ".agents/lock.json"
    tasks_path = repo_root / ".agents/current/TASKS.yaml"

    if not lock_path.is_file():
        return {"decision": "ERROR", "reason": "Missing .agents/lock.json"}
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    status = str(lock.get("status", ""))
    epoch = int(lock.get("fencing_token", 0))

    if status in {"completed", "halted"}:
        return {
            "decision": "SKIP",
            "reason": f"Goal terminated ({status}, epoch {epoch})",
            "lock_status": status,
            "epoch": epoch,
        }

    expire_dt = _parse_iso_utc(str(lock.get("expire_at", "")))
    is_expired = expire_dt is None or now_utc >= expire_dt

    if status in {"locked", "releasing"} and not is_expired:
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
        return {"decision": "ERROR", "reason": "Missing .agents/current/TASKS.yaml"}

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
        return {
            "decision": "READY_TO_RELEASE",
            "reason": "All tasks DONE/DEFERRED",
            "epoch": epoch,
        }

    # Priority 1: IN_REVIEW (independent cross-round review)
    review_candidates = [t for t in tasks if t.get("status") == "IN_REVIEW"]
    # Priority 2: Crashed IN_PROGRESS or rejected TODO (review_rounds > 0) with deps satisfied
    # Priority 3: Regular TODO with deps satisfied
    ready_todos: list[dict[str, Any]] = []
    capability_blocked: list[dict[str, Any]] = []
    for t in tasks:
        if t.get("status") not in {"TODO", "IN_PROGRESS"}:
            continue
        deps = t.get("depends_on") or []
        if not all(d in done_ids for d in deps):
            continue
        req = str(t.get("node_requirement") or "").strip()
        if req and req not in capabilities:
            capability_blocked.append(t)
            continue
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
    now: datetime | None = None,
    write_commit_msg: Path | None = None,
) -> int:
    cfg = load_config(repo_root)["protocol"]
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    plan = compute_next(repo_root, capabilities=capabilities, now=now_utc)
    if plan["decision"] != "CLAIM":
        print(f"[proto] Cannot lock: {plan['decision']} — {plan.get('reason', '')}")
        return 1

    # Bump expired task BEFORE choosing final target so we never lock a newly BLOCKED task.
    expired_tid = plan.get("expired_takeover_task")
    if expired_tid:
        prev_next_epoch = int(plan["next_epoch"])
        new_fail, blocked = _bump_task_fail_count_in_yaml(
            repo_root / ".agents/current/TASKS.yaml",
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
            (repo_root / ".agents/lock.json").write_text(
                json.dumps(unlocked, indent=2) + "\n", encoding="utf-8"
            )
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
        tasks_path = repo_root / ".agents/current/TASKS.yaml"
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

    lock_path = repo_root / ".agents/lock.json"
    lock_path.write_text(json.dumps(lock_payload, indent=2) + "\n", encoding="utf-8")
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


def cmd_unlock(repo_root: Path, *, write_commit_msg: Path | None = None) -> int:
    lock_path = repo_root / ".agents/lock.json"
    if not lock_path.is_file():
        print("[proto] FAIL: Missing .agents/lock.json")
        return 1
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    prev_task = str(lock.get("task_id", "")).strip() or "lease"
    token = int(lock.get("fencing_token", 0))
    unlocked = {
        "schema_version": 2,
        "status": "unlocked",
        "owner": "",
        "task_id": "",
        "fencing_token": token,
        "acquired_at": "",
        "heartbeat_at": "",
        "expire_at": "",
    }
    lock_path.write_text(json.dumps(unlocked, indent=2) + "\n", encoding="utf-8")
    if write_commit_msg is not None:
        write_commit_msg.parent.mkdir(parents=True, exist_ok=True)
        write_commit_msg.write_text(
            f"chore: unlock {prev_task} epoch {token}\n", encoding="utf-8"
        )
    print(f"[proto] Unlocked (preserved fencing_token={unlocked['fencing_token']}).")
    return 0


def check_invariants(
    repo_root: Path,
    *,
    strict_lock: bool = False,
    strict_soft_caps: bool = False,
) -> list[str]:
    """Blocking invariant checks across lock.json, TASKS.yaml, and PROGRESS.jsonl.

    Empirical soft caps (DECISIONS.md line count, review_rounds threshold) emit
    non-blocking warnings by default so they never override effective delivery.
    """
    cfg = load_config(repo_root)["protocol"]
    errors: list[str] = []

    lock_path = repo_root / ".agents/lock.json"
    tasks_path = repo_root / ".agents/current/TASKS.yaml"

    # 1. lock.json (hard invariant whenever .agents/current/TASKS.yaml exists)
    if tasks_path.is_file() and not lock_path.is_file():
        errors.append(".agents/lock.json: missing while .agents/current/TASKS.yaml exists")

    if lock_path.is_file():
        try:
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f".agents/lock.json: invalid JSON ({exc})")
            lock = {}
        if lock:
            if lock.get("schema_version") != 2:
                errors.append(".agents/lock.json: schema_version must be 2")
            status = str(lock.get("status", ""))
            if status not in VALID_LOCK_STATUSES:
                errors.append(f".agents/lock.json: invalid status {status!r}")
            if not isinstance(lock.get("fencing_token"), int) or lock["fencing_token"] < 0:
                errors.append(".agents/lock.json: fencing_token must be non-negative int")
            if status == "locked":
                tid = str(lock.get("task_id", "")).strip()
                if not tid:
                    errors.append(".agents/lock.json: active locked lease missing task_id")
                elif tid == "acquiring":
                    if strict_lock:
                        errors.append(
                            ".agents/lock.json: active locked lease must not use legacy 'acquiring' placeholder"
                        )
                    else:
                        print(
                            "[proto] WARN: legacy v6.2 task_id='acquiring' detected; "
                            "v7.0 slots should pass concrete task_id."
                        )
                if not str(lock.get("owner", "")).strip():
                    errors.append(".agents/lock.json: active locked lease missing owner")
                if _parse_iso_utc(str(lock.get("expire_at", ""))) is None:
                    errors.append(".agents/lock.json: active locked lease has invalid expire_at")
            elif status == "releasing":
                if _parse_iso_utc(str(lock.get("expire_at", ""))) is None:
                    errors.append(".agents/lock.json: releasing lease has invalid/missing expire_at")

    # 2. TASKS.yaml
    if tasks_path.is_file():
        parsed = parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
        tasks: list[dict[str, Any]] = parsed.get("tasks", [])
        if not tasks:
            errors.append(".agents/current/TASKS.yaml: contains no tasks")
        seen_ids: set[str] = set()
        task_map: dict[str, dict[str, Any]] = {}
        max_fail = int(cfg["max_fail_count"])
        max_rev = int(cfg["max_review_rounds"])
        for t in tasks:
            tid = str(t.get("id", "")).strip()
            if not tid:
                errors.append(".agents/current/TASKS.yaml: task missing id")
                continue
            if tid in seen_ids:
                errors.append(f".agents/current/TASKS.yaml: duplicate task id {tid!r}")
            seen_ids.add(tid)
            task_map[tid] = t
            st = str(t.get("status", ""))
            if st not in VALID_TASK_STATUSES:
                errors.append(f".agents/current/TASKS.yaml: task {tid} has invalid status {st!r}")
            fc = t.get("fail_count", 0)
            rr = t.get("review_rounds", 0)
            if not isinstance(fc, int) or fc < 0:
                errors.append(f".agents/current/TASKS.yaml: task {tid} invalid fail_count {fc!r}")
            elif fc >= max_fail and st in {"TODO", "IN_PROGRESS"}:
                errors.append(
                    f".agents/current/TASKS.yaml: task {tid} fail_count={fc} >= {max_fail} must be BLOCKED (not {st})"
                )
            if not isinstance(rr, int) or rr < 0:
                errors.append(
                    f".agents/current/TASKS.yaml: task {tid} invalid review_rounds {rr!r}"
                )
            elif rr > max_rev:
                msg = (
                    f".agents/current/TASKS.yaml: task {tid} review_rounds={rr} exceeds soft threshold {max_rev} "
                    "(never auto-pass real blockers; prioritize autonomous fix/re-scope, or set BLOCKED if unresolvable)"
                )
                if strict_soft_caps:
                    errors.append(msg)
                else:
                    print(f"[proto] WARN: {msg}")

        # Dependency existence + DAG cycle check (3-color DFS)
        for tid, t in task_map.items():
            for dep in t.get("depends_on") or []:
                if dep not in task_map:
                    errors.append(
                        f".agents/current/TASKS.yaml: task {tid} depends on unknown task {dep!r}"
                    )

        color: dict[str, int] = {}

        def _dfs(node: str) -> bool:
            color[node] = 1
            for dep in task_map[node].get("depends_on") or []:
                if dep not in task_map:
                    continue
                c = color.get(dep, 0)
                if c == 1:
                    return True
                if c == 0 and _dfs(dep):
                    return True
            color[node] = 2
            return False

        for tid in task_map:
            if color.get(tid, 0) == 0 and _dfs(tid):
                errors.append(
                    f".agents/current/TASKS.yaml: dependency cycle detected involving {tid}"
                )
                break

    # 3. DECISIONS.md soft line cap (advisory by default so doc length never blocks valid delivery)
    decisions_path = repo_root / ".agents/current/DECISIONS.md"
    if decisions_path.is_file():
        line_count = len(decisions_path.read_text(encoding="utf-8").splitlines())
        max_lines = int(cfg["max_decisions_lines"])
        if line_count > max_lines:
            msg = (
                f".agents/current/DECISIONS.md: {line_count} lines exceeds soft cap of {max_lines} lines "
                "(consider pruning obsolete notes)"
            )
            if strict_soft_caps:
                errors.append(msg)
            else:
                print(f"[proto] WARN: {msg}")

    # 4. PROGRESS.jsonl format (hard invariant)
    progress_path = repo_root / ".agents/current/PROGRESS.jsonl"
    if progress_path.is_file():
        for lineno, raw in enumerate(
            progress_path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if not raw.strip():
                continue
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError as exc:
                errors.append(f".agents/current/PROGRESS.jsonl:{lineno}: invalid JSON ({exc})")
                continue
            missing = REQUIRED_PROGRESS_KEYS - set(entry.keys())
            if missing:
                errors.append(
                    f".agents/current/PROGRESS.jsonl:{lineno}: missing keys {sorted(missing)}"
                )
            act = entry.get("action")
            if act not in VALID_PROGRESS_ACTIONS:
                errors.append(
                    f".agents/current/PROGRESS.jsonl:{lineno}: invalid action {act!r}"
                )

    return errors


def _resolve_base_ref(repo_root: Path, base_ref: str) -> str:
    if base_ref != "auto":
        return base_ref
    lock_path = repo_root / ".agents/lock.json"
    if lock_path.is_file():
        try:
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
            base_sha = str(lock.get("base_sha", "")).strip()
            if base_sha:
                chk = subprocess.run(
                    ["git", "rev-parse", "--verify", base_sha],
                    cwd=repo_root,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if chk.returncode == 0:
                    return base_sha
        except (OSError, json.JSONDecodeError):
            pass
    return "HEAD"


def verify_diff(
    repo_root: Path,
    *,
    base_ref: str,
    task_id: str | None = None,
    strict_scope: bool = False,
) -> list[str]:
    """Blocking transition audit comparing current working tree/HEAD against `base_ref`."""
    cfg = load_config(repo_root)["protocol"]
    errors: list[str] = []
    resolved_ref = _resolve_base_ref(repo_root, base_ref)

    ref_check = subprocess.run(
        ["git", "rev-parse", "--verify", resolved_ref],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if ref_check.returncode != 0:
        return [f"Invalid base_ref {resolved_ref!r}: {ref_check.stderr.strip()}"]

    diff_proc = subprocess.run(
        ["git", "diff", "--name-only", resolved_ref],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    untracked_proc = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    changed_files = sorted(
        {
            f.strip()
            for f in (diff_proc.stdout.splitlines() + untracked_proc.stdout.splitlines())
            if f.strip()
        }
    )

    old_tasks_proc = subprocess.run(
        ["git", "show", f"{resolved_ref}:.agents/current/TASKS.yaml"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    new_tasks_path = repo_root / ".agents/current/TASKS.yaml"
    if old_tasks_proc.returncode != 0 or not new_tasks_path.is_file():
        return errors

    old_parsed = parse_tasks_yaml(old_tasks_proc.stdout)
    new_parsed = parse_tasks_yaml(new_tasks_path.read_text(encoding="utf-8"))
    old_goal_id = str(old_parsed.get("goal_id", "")).strip()
    new_goal_id = str(new_parsed.get("goal_id", "")).strip()
    old_tasks = {t["id"]: t for t in old_parsed.get("tasks", [])}
    new_tasks = {t["id"]: t for t in new_parsed.get("tasks", [])}

    protected_docs = list(cfg["protected_docs"])
    doc_only_globs = list(cfg.get("doc_only_globs", DEFAULT_CONFIG["protocol"]["doc_only_globs"]))
    state_prefix = str(cfg["state_files_prefix"])

    # Cross-Goal rollover guard: allow Goal replacement ONLY when previous Goal is 100% DONE/DEFERRED.
    is_cross_goal = bool(old_goal_id and new_goal_id and old_goal_id != new_goal_id)
    skip_same_goal_rules = False
    if is_cross_goal:
        unfinished_old = sorted(
            tid for tid, t in old_tasks.items() if t.get("status") not in {"DONE", "DEFERRED"}
        )
        if not unfinished_old:
            skip_same_goal_rules = True
        else:
            errors.append(
                f"Goal transition violation: cannot change goal_id {old_goal_id!r} -> {new_goal_id!r} "
                f"while previous Goal still has unfinished tasks: {unfinished_old}"
            )

    # Protected docs MUST be checked BEFORE excluding state_prefix!
    protected_touched = [f for f in changed_files if _is_protected_doc(f, protected_docs)]
    non_state_changes = [
        f
        for f in changed_files
        if f != ".agents/lock.json"
        and (_is_protected_doc(f, protected_docs) or not f.startswith(state_prefix))
    ]
    has_code_or_protected_change = bool(protected_touched) or any(
        not _is_doc_only_path(f, protected_docs, doc_only_globs) for f in non_state_changes
    )

    if not skip_same_goal_rules:
        # Rule 1: No code/protected change straight from TODO/IN_PROGRESS to DONE
        for tid, new_t in new_tasks.items():
            old_t = old_tasks.get(tid)
            if not old_t:
                continue
            old_st = old_t.get("status")
            new_st = new_t.get("status")
            if old_st in {"TODO", "IN_PROGRESS"} and new_st == "DONE" and has_code_or_protected_change:
                errors.append(
                    f"Transition violation on {tid}: non-doc or protected files changed, "
                    f"cannot jump {old_st} -> DONE directly (must set IN_REVIEW)"
                )

        # Rule 2: Anti-evasion split check (unfinished tasks only; DONE/DEFERRED tasks are never evaded)
        evaded_parents: list[dict[str, Any]] = []
        for old_id, old_t in old_tasks.items():
            if old_t.get("status") in {"DONE", "DEFERRED"}:
                continue
            p_fail = int(old_t.get("fail_count", 0))
            p_rev = int(old_t.get("review_rounds", 0))
            if p_fail == 0 and p_rev == 0:
                continue
            if old_id not in new_tasks or new_tasks[old_id].get("status") == "DEFERRED":
                evaded_parents.append(old_t)

        added_ids = set(new_tasks) - set(old_tasks)
        if evaded_parents and added_ids:
            req_fail = max(int(t.get("fail_count", 0)) for t in evaded_parents)
            req_rev = max(int(t.get("review_rounds", 0)) for t in evaded_parents)
            for aid in sorted(added_ids):
                child = new_tasks[aid]
                if int(child.get("fail_count", 0)) < req_fail or int(
                    child.get("review_rounds", 0)
                ) < req_rev:
                    errors.append(
                        f"Anti-evasion split violation: newly added {aid} must inherit "
                        f"fail_count>={req_fail} and review_rounds>={req_rev} from replaced/deferred task"
                    )

    # Rule 3: Strict write_scope check (always anchored to committed `old_tasks`!)
    if strict_scope and task_id and task_id in old_tasks:
        scope = old_tasks[task_id].get("write_scope") or []
        if scope:
            for f in changed_files:
                if not _path_in_scope(f, scope, state_prefix, protected_docs):
                    errors.append(
                        f"write_scope violation on {task_id}: modified {f!r} outside {scope}"
                    )
        else:
            # Even when write_scope is omitted, strict_scope still protects GOAL.md and protocol scripts.
            for f in changed_files:
                if _is_protected_doc(f, protected_docs) or f.startswith(".agents/scripts/"):
                    errors.append(
                        f"write_scope violation on {task_id}: modified protected path {f!r} without explicit write_scope"
                    )

    return errors


def _is_local_loop_running(repo_root: Path) -> bool:
    """Check repo-local PID file written by forge-loop.sh (avoids cross-repo pgrep collisions)."""
    pid_file = repo_root / ".tmp/forge-loop.pid"
    if not pid_file.is_file():
        return False
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        if pid <= 0:
            return False
        os.kill(pid, 0)
        return True
    except (ValueError, OSError):
        return False


def cmd_status(repo_root: Path, *, capabilities: set[str], as_json: bool) -> int:
    ok_branch, cur_branch, exp_branch = check_integration_branch(repo_root)
    lock_path = repo_root / ".agents/lock.json"
    tasks_path = repo_root / ".agents/current/TASKS.yaml"
    lock = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path.is_file() else {}
    tasks_doc = parse_tasks_yaml(tasks_path.read_text(encoding="utf-8")) if tasks_path.is_file() else {"tasks": []}
    counts: dict[str, int] = {}
    for t in tasks_doc.get("tasks", []):
        st = str(t.get("status", "UNKNOWN"))
        counts[st] = counts.get(st, 0) + 1
    nxt = compute_next(repo_root, capabilities=capabilities)
    loop_running = _is_local_loop_running(repo_root)

    payload = {
        "branch": {
            "current": cur_branch,
            "expected": exp_branch,
            "ok": ok_branch,
        },
        "goal_id": tasks_doc.get("goal_id", ""),
        "lock": {
            "status": lock.get("status", "unknown"),
            "owner": lock.get("owner") or "",
            "task_id": lock.get("task_id") or "",
            "fencing_token": lock.get("fencing_token", 0),
            "expire_at": lock.get("expire_at") or "",
        },
        "tasks": counts,
        "next": nxt,
        "local_loop_running": loop_running,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        b_tag = "OK" if ok_branch else f"WRONG_BRANCH (expected {exp_branch})"
        print(f"[forge:status] branch={cur_branch or 'detached'} [{b_tag}] | goal={payload['goal_id'] or '-'}")
        print(
            f"[forge:status] lock={payload['lock']['status']} owner={payload['lock']['owner'] or '-'} "
            f"task={payload['lock']['task_id'] or '-'} epoch={payload['lock']['fencing_token']}"
        )
        print(f"[forge:status] tasks={counts} | local_loop={'running' if loop_running else 'stopped'}")
        print(f"[forge:status] next={nxt['decision']} task={nxt.get('task_id', '-')} {nxt.get('reason', '')}")
    return 0 if ok_branch else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AutoDev Protocol v7.0 deterministic FSM CLI")
    parser.add_argument(
        "--repo-root",
        default=str(Path(__file__).resolve().parents[2]),
        help="Repository root directory",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_status = sub.add_parser("status", help="Show branch check, lock state, task counts, and loop status")
    p_status.add_argument("--capabilities", default="", help="Comma-separated local capabilities")
    p_status.add_argument("--json", action="store_true", dest="as_json", help="JSON output")

    p_next = sub.add_parser("next", help="Compute lock status and next claimable task")
    p_next.add_argument("--capabilities", default="", help="Comma-separated local capabilities")
    p_next.add_argument("--json", action="store_true", dest="as_json", help="JSON output")
    p_next.add_argument("--allow-any-branch", action="store_true", help="Skip integration_branch guard")

    p_lock = sub.add_parser("lock", help="Acquire named lease in .agents/lock.json")
    p_lock.add_argument("--owner", required=True, help="Slot owner ID")
    p_lock.add_argument("--task-id", default=None, help="Explicit task ID (defaults to next)")
    p_lock.add_argument("--capabilities", default="", help="Comma-separated local capabilities")
    p_lock.add_argument(
        "--write-commit-msg",
        default=None,
        help="Optional path to write a plain-text, shell-safe commit message for `git commit -F`",
    )

    p_unlock = sub.add_parser("unlock", help="Release lease while preserving fencing_token")
    p_unlock.add_argument(
        "--write-commit-msg",
        default=None,
        help="Optional path to write a plain-text, shell-safe commit message for `git commit -F`",
    )

    p_check = sub.add_parser("check", help="Blocking invariant validation of .agents/ state files")
    p_check.add_argument(
        "--strict-lock",
        action="store_true",
        help="Also reject legacy v6.2 task_id='acquiring' placeholder",
    )
    p_check.add_argument(
        "--strict-soft-caps",
        action="store_true",
        help="Also treat empirical soft caps (DECISIONS.md lines, review_rounds threshold) as errors",
    )

    p_vdiff = sub.add_parser("verify-diff", help="Blocking transition & write_scope audit")
    p_vdiff.add_argument("--base-ref", default="HEAD~1", help="Git ref to diff against (or 'auto' to use lock.json base_sha)")
    p_vdiff.add_argument("--task-id", default=None, help="Task ID for write_scope verification")
    p_vdiff.add_argument("--strict-scope", action="store_true", help="Fail on write_scope escape")

    args = parser.parse_args(argv)
    repo_root = Path(args.repo_root).resolve()

    if args.cmd == "status":
        return cmd_status(repo_root, capabilities=_parse_capabilities(args.capabilities), as_json=args.as_json)

    if args.cmd == "next":
        res = compute_next(
            repo_root,
            capabilities=_parse_capabilities(args.capabilities),
            allow_any_branch=args.allow_any_branch,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(
                f"[proto] decision={res['decision']} task={res.get('task_id', '-')} "
                f"{res.get('reason', '')}"
            )
        return 0 if res["decision"] != "ERROR" else 1

    if args.cmd == "lock":
        return cmd_lock(
            repo_root,
            owner=args.owner,
            task_id=args.task_id,
            capabilities=_parse_capabilities(args.capabilities),
            write_commit_msg=Path(args.write_commit_msg) if args.write_commit_msg else None,
        )

    if args.cmd == "unlock":
        return cmd_unlock(
            repo_root,
            write_commit_msg=Path(args.write_commit_msg) if args.write_commit_msg else None,
        )

    if args.cmd == "check":
        errs = check_invariants(
            repo_root,
            strict_lock=args.strict_lock,
            strict_soft_caps=args.strict_soft_caps,
        )
        if errs:
            print("[proto] FAIL: Protocol state invariant violations:")
            for e in errs:
                print(f"  - {e}")
            return 1
        print("[proto] OK: lock.json, TASKS.yaml, and PROGRESS.jsonl hard invariants valid.")
        return 0

    if args.cmd == "verify-diff":
        errs = verify_diff(
            repo_root,
            base_ref=args.base_ref,
            task_id=args.task_id,
            strict_scope=args.strict_scope,
        )
        if errs:
            print("[proto] FAIL: Transition/scope guardrail violations:")
            for e in errs:
                print(f"  - {e}")
            return 1
        print("[proto] OK: Diff transition guardrails passed.")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
