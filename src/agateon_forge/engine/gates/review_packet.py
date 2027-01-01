"""Targeted review packet builder for a single task (V6B2-C3)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from ._runtime_bridge import load_forge_lib
from .epoch import parse_progress_text
from .registry import GateContext, run_gates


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
    for raw in write_scope:
        pat = str(raw).replace("\\", "/").strip()
        while pat.startswith("./"):
            pat = pat[2:]
        if pat and (norm == pat or _scope_to_regex(pat).match(norm)):
            return True
    return False


def _changed_files(repo_root: Path, base_ref: str, head_ref: str) -> list[str]:
    files: set[str] = set()
    base = str(base_ref or "").strip()
    head = str(head_ref or "").strip()
    if base and base.lower() != "auto":
        if head and head.upper() != "WORKTREE" and head != "HEAD":
            proc = _git(repo_root, "diff", "--name-only", "--no-renames", base, head, "--")
        else:
            proc = _git(repo_root, "diff", "--name-only", "--no-renames", base, "--")
        if proc.returncode == 0:
            files.update(line.strip() for line in proc.stdout.splitlines() if line.strip())
    else:
        proc = _git(repo_root, "diff", "--name-only", "--no-renames", "HEAD", "--")
        if proc.returncode == 0:
            files.update(line.strip() for line in proc.stdout.splitlines() if line.strip())
        untracked = _git(repo_root, "ls-files", "--others", "--exclude-standard")
        if untracked.returncode == 0:
            files.update(line.strip() for line in untracked.stdout.splitlines() if line.strip())
    return sorted(
        f
        for f in files
        if f
        and not f.startswith(".tmp/")
        and "/__pycache__/" not in f
        and not f.startswith("__pycache__/")
    )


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
        lock = repo_root / ".agents" / "lock.json"
        if lock.is_file():
            try:
                obj = json.loads(lock.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and str(obj.get("base_sha") or "").strip():
                    candidate_sha = str(obj["base_sha"]).strip()
                    base_source = "lock"
            except (OSError, ValueError):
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


def _head_full(repo_root: Path, ref: str) -> str:
    target = ref if ref and ref.upper() not in {"WORKTREE", "AUTO"} else "HEAD"
    proc = _git(repo_root, "rev-parse", "--verify", f"{target}^{{commit}}")
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _load_task_parser():
    fsm = load_forge_lib("fsm_ops")
    return fsm.parse_tasks_yaml


def build_review_packet(
    repo_root: Path,
    *,
    task_id: str,
    goal_id: str | None = None,
    base_ref: str = "auto",
    head_ref: str = "HEAD",
) -> dict[str, Any]:
    """Build the targeted review package without mutating repository state."""
    tid = str(task_id or "").strip()
    if not tid:
        return {"schema_version": 1, "ok": False, "error_code": "TASK_ID_REQUIRED", "error": "--task-id is required"}
    root = Path(repo_root)
    goal_dir = root / ".agents" / "goals" / str(goal_id) if goal_id else None
    if goal_dir is None or not (goal_dir / "TASKS.yaml").is_file():
        coord_path = root / ".agents" / "coordination.json"
        if goal_id is None and coord_path.is_file():
            try:
                coord = json.loads(coord_path.read_text(encoding="utf-8"))
                goals = coord.get("active_goals") if isinstance(coord, dict) else {}
                if isinstance(goals, dict) and goals:
                    gid = sorted(goals)[0]
                    entry = goals[gid] if isinstance(goals[gid], dict) else {}
                    goal_dir = root / str(entry.get("goal_dir") or f".agents/goals/{gid}")
                    goal_id = gid
            except (OSError, ValueError):
                pass
        if goal_dir is None or not (goal_dir / "TASKS.yaml").is_file():
            goal_dir = root / ".agents" / "current"
    tasks_path = goal_dir / "TASKS.yaml"
    if not tasks_path.is_file():
        return {
            "schema_version": 1,
            "ok": False,
            "error_code": "TASKS_NOT_FOUND",
            "error": f"Missing {tasks_path}",
        }
    parse_tasks = _load_task_parser()
    parsed = parse_tasks(tasks_path.read_text(encoding="utf-8"))
    gid = str(parsed.get("goal_id") or goal_id or goal_dir.name).strip()
    task_obj = next((t for t in parsed.get("tasks", []) if str(t.get("id") or "").strip() == tid), None)
    if task_obj is None:
        return {
            "schema_version": 1,
            "ok": False,
            "error_code": "TASK_NOT_FOUND",
            "error": f"Task {tid!r} not found in {tasks_path}",
            "goal_id": gid,
            "task_id": tid,
        }
    resolved_base = _resolve_base(
        root,
        base_ref,
        task_status=str(task_obj.get("status") or ""),
        task_id=tid,
        goal_id=gid,
    )
    head = str(head_ref or "HEAD").strip()
    head_full = _head_full(root, head)
    changed = _changed_files(root, resolved_base, head)
    write_scope = [str(x).replace("\\", "/") for x in (task_obj.get("write_scope") or []) if str(x).strip()]
    in_scope = [f for f in changed if path_in_write_scope(f, write_scope)]
    out_scope = [f for f in changed if f not in in_scope]

    clauses = [str(c).strip() for c in (task_obj.get("clauses") or []) if str(c).strip()]
    obligations: dict[str, Any] = {}
    acc_path = goal_dir / "ACCEPTANCE.json"
    if acc_path.is_file():
        try:
            acc = json.loads(acc_path.read_text(encoding="utf-8"))
            all_obs = acc.get("obligations") if isinstance(acc, dict) else {}
            if isinstance(all_obs, dict):
                for oid, ob in all_obs.items():
                    oid_s = str(oid).strip()
                    ref = str(ob.get("refines") or "").strip() if isinstance(ob, dict) else ""
                    if not clauses or oid_s in clauses or (ref and ref in clauses):
                        obligations[oid_s] = ob
        except (OSError, ValueError):
            obligations = {}

    receipt_summary: dict[str, Any] = {"present": False}
    receipt_path = goal_dir / "evidence" / f"verify-{tid}.json"
    receipt_obj: dict[str, Any] | None = None
    if receipt_path.is_file() and not receipt_path.is_symlink():
        try:
            rec = json.loads(receipt_path.read_text(encoding="utf-8"))
            if isinstance(rec, dict):
                receipt_obj = rec
                receipt_summary = {
                    "present": True,
                    "path": receipt_path.relative_to(root).as_posix(),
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
            receipt_summary = {"present": True, "path": receipt_path.relative_to(root).as_posix(), "error": "invalid JSON"}

    progress_path = goal_dir / "PROGRESS.jsonl"
    entries = parse_progress_text(progress_path.read_text(encoding="utf-8")) if progress_path.is_file() else []
    ctx = GateContext(
        repo_root=root,
        goal_id=gid,
        task_id=tid,
        task_obj=task_obj,
        verify_cmd=str(task_obj.get("verify_cmd") or "").strip(),
        receipt=receipt_obj,
        env_fingerprint=str((receipt_obj or {}).get("env_fingerprint") or ""),
        progress_entries=entries,
        ref=head_full or "HEAD",
    )
    gate_report = run_gates(ctx, names=["causal_epoch", "verification_binding"])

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


__all__ = ["build_review_packet", "path_in_write_scope"]
