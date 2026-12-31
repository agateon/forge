"""YAML rendering, scope overlap checks, archive, init-goal, pre-claim recovery, and status."""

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
    from . import auto_exec, config_policy, coordination, hosting, research_evidence, state_store, verify_signals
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
    research_evidence = _load_sibling('research_evidence')
    state_store = _load_sibling('state_store')
    verify_signals = _load_sibling('verify_signals')

_PROTO: Any = None


def bind_facade(facade: Any) -> None:
    global _PROTO
    _PROTO = facade


def _f(name: str) -> Any:
    if _PROTO is None:
        raise RuntimeError(f"{__name__} facade not bound before accessing {name}")
    return getattr(_PROTO, name)


def _yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    s = str(value)
    if not s or any(ch in s for ch in (":", "#", "[", "]", "{", "}", ",", "\n", '"', "'")) or s[0] in (" ", "-", "?", "*") or s[-1] == " ":
        return json.dumps(s, ensure_ascii=False)
    return s

def _render_tasks_yaml(goal_id: str, tasks: list[dict[str, Any]]) -> str:
    lines = [f"goal_id: {_yaml_scalar(goal_id)}"]
    if not tasks:
        lines.append("tasks: []")
        return "\n".join(lines) + "\n"
    lines.append("tasks:")
    for t in tasks:
        lines.append(f"  - id: {_yaml_scalar(t['id'])}")
        for key in ("milestone", "title", "status"):
            if key in t and t[key] is not None:
                lines.append(f"    {key}: {_yaml_scalar(t[key])}")
        for list_key in ("clauses", "context_files", "write_scope", "bdd_criteria"):
            vals = t.get(list_key)
            if vals:
                lines.append(f"    {list_key}:")
                for item in vals:
                    lines.append(f"      - {_yaml_scalar(item)}")
        deps = t.get("depends_on") or []
        if deps:
            lines.append("    depends_on: [" + ", ".join(_yaml_scalar(d) for d in deps) + "]")
        else:
            lines.append("    depends_on: []")
        lines.append(f"    fail_count: {int(t.get('fail_count', 0))}")
        lines.append(f"    review_rounds: {int(t.get('review_rounds', 0))}")
        if t.get("node_requirement"):
            lines.append(f"    node_requirement: {_yaml_scalar(t['node_requirement'])}")
        for bool_key in ("verify_deterministic", "deterministic", "reusable", "independent"):
            if isinstance(t.get(bool_key), bool):
                lines.append(f"    {bool_key}: {'true' if t[bool_key] else 'false'}")
        for str_key in ("environment", "obligation_kind", "verification_kind"):
            if t.get(str_key):
                lines.append(f"    {str_key}: {_yaml_scalar(t[str_key])}")
        if t.get("obligation_kinds"):
            lines.append("    obligation_kinds: [" + ", ".join(_yaml_scalar(x) for x in t["obligation_kinds"]) + "]")
        if t.get("verify_cmd"):
            lines.append(f"    verify_cmd: {_yaml_scalar(t['verify_cmd'])}")
    return "\n".join(lines) + "\n"

def _glob_static_prefix(pattern: str) -> str:
    norm = re.sub(r"^(?:\./)+", "", pattern.strip())
    for idx, ch in enumerate(norm):
        if ch in "*?[":
            return norm[:idx]
    return norm

def _globs_may_overlap(a: str, b: str) -> bool:
    na = re.sub(r"^(?:\./)+", "", a.strip())
    nb = re.sub(r"^(?:\./)+", "", b.strip())
    if not na or not nb:
        return False
    if na == nb:
        return True
    if _PROTO._matches_glob(na, nb) or _PROTO._matches_glob(nb, na):
        return True
    pa, pb = _glob_static_prefix(na), _glob_static_prefix(nb)
    if pa == na and pb == nb:
        return False
    if not pa or not pb:
        return True
    return pa.startswith(pb) or pb.startswith(pa)

def _find_concurrent_scope_overlaps(tasks: list[dict[str, Any]]) -> list[str]:
    task_map = {str(t["id"]): t for t in tasks}
    ancestors: dict[str, set[str]] = {}

    def get_ancestors(tid: str) -> set[str]:
        if tid in ancestors:
            return ancestors[tid]
        seen: set[str] = set()
        stack = list(task_map[tid].get("depends_on") or [])
        while stack:
            dep = stack.pop()
            if dep in task_map and dep not in seen:
                seen.add(dep)
                stack.extend(task_map[dep].get("depends_on") or [])
        ancestors[tid] = seen
        return seen

    overlaps: list[str] = []
    ids = [str(t["id"]) for t in tasks]
    for i, a_id in enumerate(ids):
        scope_a = [str(x) for x in (task_map[a_id].get("write_scope") or [])]
        if not scope_a:
            continue
        for b_id in ids[i + 1 :]:
            scope_b = [str(x) for x in (task_map[b_id].get("write_scope") or [])]
            if not scope_b:
                continue
            if a_id in get_ancestors(b_id) or b_id in get_ancestors(a_id):
                continue
            hits = sorted({f"{ga} <-> {gb}" for ga in scope_a for gb in scope_b if _globs_may_overlap(ga, gb)})
            if hits:
                overlaps.append(f"{a_id} & {b_id}: {', '.join(hits)}")
    return overlaps

def cmd_archive(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    archive_name: str | None = None,
    force_incomplete: bool = False,
    reason: str = "",
    write_commit_msg: Path | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
) -> int:
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    if coordination.is_unified_state(repo_root):
        coord_path = repo_root / coordination.COORDINATION_REL
        try:
            coord = coordination._ensure_coord_defaults(coordination.load_coordination(repo_root))
        except Exception as exc:
            print(f"[proto] FAIL: Unable to load {coordination.COORDINATION_REL}: {exc}")
            return 1
        active_goals = coord.get("active_goals") or {}
        if not isinstance(active_goals, dict) or not active_goals:
            print("[proto] FAIL: No active goals in .agents/coordination.json; nothing to archive.")
            return 1
        req_gid = str(goal_id or "").strip()
        if req_gid:
            if req_gid not in active_goals:
                print(
                    f"[proto] FAIL: Goal {req_gid!r} is not registered in "
                    f"{coordination.COORDINATION_REL} active_goals ({sorted(active_goals)})."
                )
                return 1
            resolved_gid = req_gid
        else:
            resolved_gid = coordination._resolve_default_goal_id(coord)
            if not resolved_gid or resolved_gid not in active_goals:
                resolved_gid = sorted(active_goals)[0]

        goal_entry = active_goals.get(resolved_gid) if isinstance(active_goals.get(resolved_gid), dict) else {}
        goal_rel = str(goal_entry.get("goal_dir") or f"{coordination.GOALS_DIR_REL}/{resolved_gid}").rstrip("/")
        goal_dir = repo_root / goal_rel
        tasks_path = goal_dir / "TASKS.yaml"
        token = int(coord.get("fencing_token", 0) or 0)

        for uk, lobj in (coord.get("leases") or {}).items():
            if not isinstance(lobj, dict):
                continue
            lease_gid = str(lobj.get("goal_id") or "").strip()
            if lease_gid != resolved_gid and not str(uk).startswith(f"{resolved_gid}/"):
                continue
            if coordination._is_lease_active(lobj, now_utc):
                exp = str(lobj.get("expires_at") or lobj.get("expire_at") or "")
                print(
                    f"[proto] FAIL: Cannot archive Goal {resolved_gid!r} while active lease {uk!r} is held by "
                    f"{lobj.get('owner', '')} until {exp}."
                )
                return 1

        if not tasks_path.is_file():
            print(f"[proto] FAIL: Missing {goal_rel}/TASKS.yaml")
            return 1
        parsed = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
        tasks: list[dict[str, Any]] = parsed.get("tasks", [])
        if not tasks:
            print(f"[proto] FAIL: {goal_rel}/TASKS.yaml is already empty; nothing to archive.")
            return 1

        parsed_gid = str(parsed.get("goal_id", "")).strip() or resolved_gid
        target_name = (archive_name or resolved_gid).strip()
        if not target_name or ".." in target_name or not re.fullmatch(r"[A-Za-z0-9._-]+", target_name):
            print(f"[proto] FAIL: Invalid archive name {target_name!r}.")
            return 1

        archive_dir = repo_root / ".agents/archive" / target_name
        if archive_dir.exists():
            print(
                f"[proto] FAIL: Archive target .agents/archive/{target_name} already exists; "
                "pass --archive-name <unique-name> to preserve complete history."
            )
            return 1

        unfinished = [
            str(t.get("id", "")) for t in tasks if t.get("status") not in {"DONE", "DEFERRED"}
        ]
        has_release_gate = any(t.get("id") == "T999" for t in tasks) or (goal_dir / "ACCEPTANCE.json").exists()
        release_errors = _PROTO._release_task_errors(repo_root, parsed, require=has_release_gate) if has_release_gate else []

        goal_status = str(goal_entry.get("status") or "").strip().upper()
        needs_accepted_status = has_release_gate and goal_status not in {"ACCEPTED", "COMPLETED"}
        if unfinished or release_errors or needs_accepted_status:
            if not force_incomplete:
                if unfinished:
                    print(
                        f"[proto] FAIL: Goal {parsed_gid!r} has unfinished tasks ({', '.join(unfinished)}). "
                        "Complete them or pass --force-incomplete --reason <why>."
                    )
                if needs_accepted_status:
                    print(
                        f"[proto] FAIL: Release-gated Goal {parsed_gid!r} must reach status 'ACCEPTED' "
                        f"(or 'COMPLETED') before archival; current status is {goal_status!r}."
                    )
                for err in release_errors:
                    print(f"[proto] FAIL: {err}")
                return 1
            if not reason.strip():
                print("[proto] FAIL: --force-incomplete requires a non-empty --reason.")
                return 1

        if dry_run:
            print(
                f"[proto] DRY-RUN: Would archive {goal_rel}/ ({parsed_gid}, {len(tasks)} tasks) -> "
                f".agents/archive/{target_name}/ and remove {resolved_gid!r} from active_goals "
                f"(fencing_token={token})."
            )
            return 0

        orig_coord_bytes = coord_path.read_bytes()
        ps_path = repo_root / ".agents/project-state.json"
        orig_ps_bytes = ps_path.read_bytes() if ps_path.is_file() else None
        archive_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(goal_dir), str(archive_dir))
        if force_incomplete:
            unfinished_sorted = sorted(
                str(t.get("id", ""))
                for t in tasks
                if t.get("status") not in {"DONE", "DEFERRED"} or (t.get("id") == "T999" and t.get("status") != "DONE")
            )
            abort_meta = {
                "schema_version": 1,
                "goal_id": parsed_gid,
                "disposition": "aborted_incomplete",
                "reason": reason.strip(),
                "unfulfilled_tasks": unfinished_sorted,
                "unfulfilled_release": bool(needs_accepted_status or bool(release_errors)),
                "release_errors": release_errors,
                "archived_at": _PROTO._format_iso_utc(now_utc),
                "fencing_token": token,
            }
            (archive_dir / "ARCHIVE_META.json").write_text(
                json.dumps(abort_meta, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        try:
            coord["active_goals"].pop(resolved_gid, None)
            for uk in list((coord.get("leases") or {}).keys()):
                lobj = coord["leases"].get(uk)
                if isinstance(lobj, dict) and (
                    str(lobj.get("goal_id") or "").strip() == resolved_gid
                    or str(uk).startswith(f"{resolved_gid}/")
                ):
                    coord["leases"].pop(uk, None)
            coord["fencing_token"] = token
            coordination.save_coordination(repo_root, coord)

            if ps_path.is_file():
                ps = _PROTO.load_project_state(repo_root)
                ps["last_archived_goal"] = parsed_gid
                if not force_incomplete:
                    ps["last_completed_goal"] = parsed_gid
                _PROTO.save_project_state(repo_root, ps)

            post_errs = _PROTO.check_invariants(repo_root)
            if post_errs:
                raise RuntimeError("; ".join(post_errs))
        except Exception as exc:
            if archive_dir.exists():
                meta_file = archive_dir / "ARCHIVE_META.json"
                if meta_file.exists():
                    meta_file.unlink()
                goal_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(archive_dir), str(goal_dir))
            coord_path.write_bytes(orig_coord_bytes)
            if orig_ps_bytes is not None:
                ps_path.write_bytes(orig_ps_bytes)
            print(f"[proto] FAIL: Archive rolled back cleanly after error: {exc}")
            return 1

        if write_commit_msg is not None:
            write_commit_msg.parent.mkdir(parents=True, exist_ok=True)
            write_commit_msg.write_text(
                f"chore: archive {parsed_gid} to {target_name} epoch {token}\n",
                encoding="utf-8",
            )
        print(
            f"[proto] Archived {parsed_gid} -> .agents/archive/{target_name}/; "
            f"removed from {coordination.COORDINATION_REL} active_goals (preserved fencing_token={token})."
        )
        return 0

    lock_path = repo_root / ".agents/lock.json"
    current_dir = repo_root / ".agents/current"
    tasks_path = current_dir / "TASKS.yaml"

    if not lock_path.is_file():
        print("[proto] FAIL: Missing .agents/lock.json")
        return 1
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    status = str(lock.get("status", ""))
    token = int(lock.get("fencing_token", 0))
    expire_dt = _PROTO._parse_iso_utc(str(lock.get("expire_at", "")))
    is_expired = expire_dt is None or now_utc >= expire_dt
    if status in {"locked", "releasing"} and not is_expired:
        print(
            f"[proto] FAIL: Cannot archive while active {status} lease is held by "
            f"{lock.get('owner', '')} until {lock.get('expire_at', '')}."
        )
        return 1

    if not tasks_path.is_file():
        print("[proto] FAIL: Missing .agents/current/TASKS.yaml")
        return 1
    parsed = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    tasks: list[dict[str, Any]] = parsed.get("tasks", [])
    if not tasks:
        print("[proto] FAIL: .agents/current/TASKS.yaml is already empty; nothing to archive.")
        return 1

    goal_id = str(parsed.get("goal_id", "")).strip() or "archived-goal"
    target_name = (archive_name or goal_id).strip()
    if not target_name or ".." in target_name or not re.fullmatch(r"[A-Za-z0-9._-]+", target_name):
        print(f"[proto] FAIL: Invalid archive name {target_name!r}.")
        return 1

    archive_dir = repo_root / ".agents/archive" / target_name
    if archive_dir.exists():
        print(
            f"[proto] FAIL: Archive target .agents/archive/{target_name} already exists; "
            "pass --archive-name <unique-name> to preserve complete history."
        )
        return 1

    unfinished = [
        str(t.get("id", "")) for t in tasks if t.get("status") not in {"DONE", "DEFERRED"}
    ]
    has_release_gate = any(t.get("id") == "T999" for t in tasks) or (current_dir / "ACCEPTANCE.json").exists()
    release_errors = _PROTO._release_task_errors(repo_root, parsed, require=has_release_gate) if has_release_gate else []

    needs_completed_lock = has_release_gate and status != "completed"
    if unfinished or release_errors or needs_completed_lock:
        if not force_incomplete:
            if unfinished:
                print(
                    f"[proto] FAIL: Goal {goal_id!r} has unfinished tasks ({', '.join(unfinished)}). "
                    "Complete them or pass --force-incomplete --reason <why>."
                )
            if needs_completed_lock:
                print(
                    f"[proto] FAIL: Release-gated Goal {goal_id!r} must reach lock status 'completed' "
                    f"(formal delivery verified) before archival; current status is {status!r}. "
                    f"Run `{verify_signals.default_python_cmd()} .agents/scripts/proto.py complete-release` first."
                )
            for err in release_errors:
                print(f"[proto] FAIL: {err}")
            return 1
        if not reason.strip():
            print("[proto] FAIL: --force-incomplete requires a non-empty --reason.")
            return 1

    if dry_run:
        print(
            f"[proto] DRY-RUN: Would archive .agents/current/ ({goal_id}, {len(tasks)} tasks) -> "
            f".agents/archive/{target_name}/ and set lock.json to halted (fencing_token={token})."
        )
        return 0

    orig_lock_bytes = lock_path.read_bytes()
    ps_path = repo_root / ".agents/project-state.json"
    orig_ps_bytes = ps_path.read_bytes() if ps_path.is_file() else None
    archive_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(current_dir), str(archive_dir))
    if force_incomplete:
        unfinished_sorted = sorted(
            str(t.get("id", ""))
            for t in tasks
            if t.get("status") not in {"DONE", "DEFERRED"} or (t.get("id") == "T999" and t.get("status") != "DONE")
        )
        abort_meta = {
            "schema_version": 1,
            "goal_id": goal_id,
            "disposition": "aborted_incomplete",
            "reason": reason.strip(),
            "unfulfilled_tasks": unfinished_sorted,
            "unfulfilled_release": bool(needs_completed_lock or bool(release_errors)),
            "release_errors": release_errors,
            "archived_at": _PROTO._format_iso_utc(now_utc),
            "fencing_token": token,
        }
        (archive_dir / "ARCHIVE_META.json").write_text(
            json.dumps(abort_meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    try:
        current_dir.mkdir(parents=True, exist_ok=True)
        (current_dir / "GOAL.md").write_text("# Goal (Halted — Awaiting Next Goal)\n", encoding="utf-8")
        (current_dir / "TASKS.yaml").write_text('goal_id: ""\ntasks: []\n', encoding="utf-8")
        (current_dir / "DECISIONS.md").write_text("# Decisions\n", encoding="utf-8")
        (current_dir / "HANDOFF.md").write_text(
            f"# Handoff\n\nArchived previous Goal `{goal_id}` to `.agents/archive/{target_name}/`. "
            "Lock is `halted` awaiting next Goal planning.\n",
            encoding="utf-8",
        )
        (current_dir / "PROGRESS.jsonl").write_text("", encoding="utf-8")

        halted_lock = {
            "schema_version": 2,
            "status": "halted",
            "owner": "",
            "task_id": "",
            "fencing_token": token,
            "acquired_at": "",
            "heartbeat_at": "",
            "expire_at": "",
        }
        lock_path.write_text(json.dumps(halted_lock, indent=2) + "\n", encoding="utf-8")

        if ps_path.is_file():
            ps = _PROTO.load_project_state(repo_root)
            ps["last_archived_goal"] = goal_id
            if not force_incomplete:
                ps["last_completed_goal"] = goal_id
            _PROTO.save_project_state(repo_root, ps)

        post_errs = _PROTO.check_invariants(repo_root)
        if post_errs:
            raise RuntimeError("; ".join(post_errs))
    except Exception as exc:
        shutil.rmtree(current_dir, ignore_errors=True)
        if archive_dir.exists():
            meta_file = archive_dir / "ARCHIVE_META.json"
            if meta_file.exists():
                meta_file.unlink()
            shutil.move(str(archive_dir), str(current_dir))
        lock_path.write_bytes(orig_lock_bytes)
        if orig_ps_bytes is not None:
            ps_path.write_bytes(orig_ps_bytes)
        print(f"[proto] FAIL: Archive rolled back cleanly after error: {exc}")
        return 1

    if write_commit_msg is not None:
        write_commit_msg.parent.mkdir(parents=True, exist_ok=True)
        write_commit_msg.write_text(
            f"chore: archive {goal_id} to {target_name} epoch {token}\n",
            encoding="utf-8",
        )
    print(
        f"[proto] Archived {goal_id} -> .agents/archive/{target_name}/; "
        f"reset .agents/current/ to halted dormant state (preserved fencing_token={token})."
    )
    return 0

_INIT_GOAL_SPEC_SCHEMA_EXAMPLE: dict[str, Any] = {
    "goal_id": "G1",
    "title": "Short Goal title",
    "summary": "One-sentence Goal summary",
    "authority_refs": ["README.md"],
    "clauses": [{"id": "G1-C1", "text": "Verifiable acceptance criterion"}],
    "tasks": [
        {
            "id": "T101",
            "title": "Implement feature and targeted tests",
            "write_scope": ["src/<module>", "tests/<module_test>"],
            "verify_cmd": "<project-native-targeted-verify-cmd>",
        }
    ],
    "verify_cmd_examples": {
        "c": "cc -Wall -Wextra -o app_test src/main.c src/lib.c && ./app_test",
        "go": "go test ./pkg/feature",
        "rust": "cargo test --package app feature::tests",
        "js": "npm test -- feature.test.js",
        "python": "pytest -q tests/test_feature.py",
    },
}

_INIT_GOAL_SCHEMA_HINT = "Hint: run `python3 .agents/scripts/proto.py init-goal --schema` to print a minimal valid JSON spec template."


def _check_release_branch_ancestor(repo_root: Path, release_branch: str = "main") -> tuple[bool, str]:
    """Verify whether origin/<release_branch> (when present) is an ancestor of HEAD."""
    ref = f"origin/{release_branch}"
    chk = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", ref],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if chk.returncode != 0:
        return True, ""
    anc = subprocess.run(
        ["git", "merge-base", "--is-ancestor", ref, "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if anc.returncode == 0:
        return True, ""
    return (
        False,
        f"ANCESTOR_DRIFT: {ref} ({chk.stdout.strip()[:12]}) is not an ancestor of current HEAD; "
        f"sync with {ref} before initializing a new Goal to avoid late delivery-projection conflicts.",
    )


def _build_acceptance_scaffold(
    goal_id: str,
    goal_obligation_digest: str,
    clauses: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministically compile ACCEPTANCE.json obligations and digest from Goal clauses."""
    obligations: dict[str, Any] = {}
    for c in clauses:
        app_val = str(c.get("applicability") or "REQUIRED").upper()
        env_val = str(c.get("environment") or "TARGET").upper()
        ob: dict[str, Any] = {
            "criterion": str(c["text"]).strip(),
            "applicability": app_val,
        }
        if app_val == "NOT_APPLICABLE":
            ob["reason"] = str(c.get("reason") or "Declared non-applicable in Goal").strip()
            ob["authority_ref"] = str(c.get("authority_ref") or "Goal authorization").strip()
        else:
            ob["environment"] = env_val
            if "independent" in c:
                ob["independent"] = bool(c["independent"])
            if isinstance(c.get("evidence_contract"), dict):
                ob["evidence_contract"] = dict(c["evidence_contract"])
            if isinstance(c.get("required_evidence"), dict):
                ob["required_evidence"] = dict(c["required_evidence"])
        obligations[str(c["id"])] = ob
    return {
        "schema_version": 1,
        "goal_id": goal_id,
        "goal_obligation_digest": goal_obligation_digest,
        "obligations": obligations,
    }


def cmd_init_goal(
    repo_root: Path,
    *,
    from_json: Path,
    acceptance_mode: str = "task",
    strict_disjoint: bool = False,
    unlock: bool = False,
    force_skip_kickoff_review: bool | None = None,
    write_commit_msg: Path | None = None,
    dry_run: bool = False,
    scaffold_acceptance: bool = False,
    check_release_ancestor: bool = False,
    now: datetime | None = None,
) -> int:
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    policy = _PROTO._load_project_policy(repo_root)
    if policy["explicit_stop"] or policy["authorization_revoked"]:
        why = "explicit_stop" if policy["explicit_stop"] else "authorization_revoked"
        print(
            f"[proto] FAIL: Cannot initialize new Goal: STOP_REVOKED ({why}) — "
            "project operation is stopped."
        )
        return 1
    rel_branch = str(policy.get("release_branch") or "main").strip() or "main"
    anc_ok, anc_msg = _check_release_branch_ancestor(repo_root, release_branch=rel_branch)
    if not anc_ok:
        if check_release_ancestor:
            print(f"[proto] FAIL: {anc_msg}")
            return 1
        print(f"[proto] WARN: {anc_msg}")
    is_unified = coordination.is_unified_state(repo_root)
    lock_path = repo_root / ".agents/lock.json"
    coord_path = repo_root / coordination.COORDINATION_REL

    if acceptance_mode == "task" and unlock and force_skip_kickoff_review is False:
        print(
            "[proto] FAIL: KICKOFF_REVIEW_REQUIRED: Cannot combine --acceptance-mode task with --unlock "
            "before independent kickoff review (T001). Omit --unlock to stay halted for review, or pass "
            "--force-skip-kickoff-review explicitly."
        )
        return 1

    if not from_json.is_file():
        print(f"[proto] FAIL: Spec JSON file not found: {from_json}")
        return 1

    coord: dict[str, Any] = {}
    lock: dict[str, Any] = {}
    if is_unified:
        coord = coordination._ensure_coord_defaults(coordination.load_coordination(repo_root))
        for uk, lobj in (coord.get("leases") or {}).items():
            if isinstance(lobj, dict) and coordination._is_lease_active(lobj, now_utc):
                exp = str(lobj.get("expires_at") or lobj.get("expire_at") or "")
                print(
                    f"[proto] FAIL: Cannot initialize new Goal while active lease {uk!r} is held by "
                    f"{lobj.get('owner', '')} until {exp}."
                )
                return 1
        token = int(coord.get("fencing_token", 0) or 0)
    else:
        if lock_path.is_file():
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
            status = str(lock.get("status", ""))
            expire_dt = _PROTO._parse_iso_utc(str(lock.get("expire_at", "")))
            is_expired = expire_dt is None or now_utc >= expire_dt
            if status in {"locked", "releasing"} and not is_expired:
                print(
                    f"[proto] FAIL: Cannot initialize new Goal while active {status} lease is held by "
                    f"{lock.get('owner', '')} until {lock.get('expire_at', '')}."
                )
                return 1
        token = int(lock.get("fencing_token", 0))

    try:
        spec = json.loads(from_json.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"[proto] FAIL: Invalid JSON in {from_json}: {exc}")
        return 1
    if not isinstance(spec, dict):
        print("[proto] FAIL: Goal spec must be a JSON object.")
        print(_INIT_GOAL_SCHEMA_HINT)
        return 1

    goal_id = str(spec.get("goal_id", "")).strip()
    title = str(spec.get("title", "")).strip()
    if not re.fullmatch(r"[A-Z][A-Z0-9]*\d+", goal_id):
        print(f"[proto] FAIL: Invalid goal_id {goal_id!r} (expected e.g. G2, F1, M1).")
        print(_INIT_GOAL_SCHEMA_HINT)
        return 1
    if not title:
        print("[proto] FAIL: Goal spec missing non-empty title.")
        print(_INIT_GOAL_SCHEMA_HINT)
        return 1

    if is_unified:
        target_goal_rel = f"{coordination.GOALS_DIR_REL}/{goal_id}"
        current_dir = repo_root / target_goal_rel
        ref_rel_prefix = "../../../"
    else:
        target_goal_rel = ".agents/current"
        current_dir = repo_root / ".agents/current"
        ref_rel_prefix = "../../"
    tasks_path = current_dir / "TASKS.yaml"

    # Forbid overwriting any unarchived Goal (unfinished OR completed)
    if tasks_path.is_file():
        existing = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
        if existing.get("tasks"):
            print(
                f"[proto] FAIL: {target_goal_rel}/TASKS.yaml still contains an unarchived Goal. "
                f"Run `{verify_signals.default_python_cmd()} .agents/scripts/proto.py archive` first."
            )
            return 1
    for leftover in ("ACCEPTANCE.json", "RELEASE.json"):
        if (current_dir / leftover).exists():
            print(
                f"[proto] FAIL: {target_goal_rel}/{leftover} still exists from a previous Goal. "
                f"Run `{verify_signals.default_python_cmd()} .agents/scripts/proto.py archive` first."
            )
            return 1

    authority_refs = spec.get("authority_refs") or []
    if not isinstance(authority_refs, list):
        print("[proto] FAIL: authority_refs must be a list of repo-relative file paths.")
        return 1
    resolved_root = repo_root.resolve()
    clean_refs: list[str] = []
    for ref in authority_refs:
        ref_str = str(ref).strip()
        if not ref_str or ".." in Path(ref_str).parts:
            print(f"[proto] FAIL: Invalid authority_ref path {ref_str!r}.")
            return 1
        target = (resolved_root / ref_str).resolve()
        try:
            target.relative_to(resolved_root)
        except ValueError:
            print(f"[proto] FAIL: authority_ref escapes repository root: {ref_str!r}.")
            return 1
        if not target.is_file():
            print(f"[proto] FAIL: authority_ref does not exist: {ref_str!r}.")
            return 1
        clean_refs.append(ref_str)

    raw_clauses = spec.get("clauses")
    if not isinstance(raw_clauses, list) or not raw_clauses:
        print("[proto] FAIL: Goal spec must provide at least one numbered clause in `clauses`.")
        print(_INIT_GOAL_SCHEMA_HINT)
        return 1
    clause_re = re.compile(rf"^{re.escape(goal_id)}-C\d+$")
    authority_clause_re = coordination.EXACT_OBLIGATION_ID_RE
    seen_clauses: set[str] = set()
    clauses: list[dict[str, Any]] = []
    for item in raw_clauses:
        if not isinstance(item, dict):
            print("[proto] FAIL: Each clause entry must be an object.")
            return 1
        cid = str(item.get("id", "")).strip()
        ctext = str(item.get("text", "")).strip()
        id_valid = bool(clause_re.fullmatch(cid)) or (bool(clean_refs) and bool(authority_clause_re.fullmatch(cid)))
        if not id_valid or not ctext:
            print(
                f"[proto] FAIL: Invalid clause {item!r} "
                f"(expected id={goal_id}-C<n> or inherited authority obligation ID when authority_refs is provided, "
                f"and non-empty text)."
            )
            return 1
        if cid in seen_clauses:
            print(f"[proto] FAIL: Duplicate clause id {cid!r}.")
            return 1
        seen_clauses.add(cid)
        clauses.append(item)

    inheritance = coordination.verify_authority_obligation_inheritance(repo_root, clean_refs, clauses)
    if not inheritance["ok"]:
        for err in inheritance["errors"]:
            print(f"[proto] FAIL: {err}")
        return 1
    goal_obligation_digest = str(inheritance["goal_obligation_digest"])

    raw_tasks = spec.get("tasks") or []
    if not isinstance(raw_tasks, list):
        print("[proto] FAIL: `tasks` must be a list.")
        return 1

    built_tasks: list[dict[str, Any]] = []
    provided_ids: set[str] = set()
    for item in raw_tasks:
        if not isinstance(item, dict):
            print("[proto] FAIL: Each task must be an object.")
            return 1
        tid = str(item.get("id", "")).strip()
        ttitle = str(item.get("title", "")).strip()
        if not tid or not ttitle:
            print(f"[proto] FAIL: Task missing id or title: {item!r}.")
            return 1
        if tid in provided_ids:
            print(f"[proto] FAIL: Duplicate task id {tid!r}.")
            return 1
        provided_ids.add(tid)
        task_clauses = [str(c).strip() for c in (item.get("clauses") or []) if str(c).strip()]
        unknown_clauses = [c for c in task_clauses if c not in seen_clauses]
        if unknown_clauses:
            print(f"[proto] FAIL: Task {tid} references unknown Goal clause(s): {unknown_clauses}.")
            return 1
        verify_cmd = str(item.get("verify_cmd", "")).strip()
        if not verify_cmd:
            print(f"[proto] FAIL: Task {tid} missing non-empty verify_cmd.")
            return 1
        t_entry: dict[str, Any] = {
            "id": tid,
            "milestone": str(item.get("milestone") or goal_id),
            "title": ttitle,
            "clauses": task_clauses,
            "context_files": [str(x) for x in (item.get("context_files") or [])],
            "write_scope": [str(x) for x in (item.get("write_scope") or [])],
            "bdd_criteria": [str(x) for x in (item.get("bdd_criteria") or [])],
            "status": "TODO",
            "depends_on": [str(d) for d in (item.get("depends_on") or [])],
            "fail_count": 0,
            "review_rounds": 0,
            "node_requirement": str(item.get("node_requirement") or "").strip(),
            "verify_cmd": verify_cmd,
        }
        for bool_key in ("verify_deterministic", "deterministic", "reusable", "independent"):
            if isinstance(item.get(bool_key), bool):
                t_entry[bool_key] = item[bool_key]
        for str_key in ("environment", "obligation_kind", "verification_kind"):
            if str(item.get(str_key) or "").strip():
                t_entry[str_key] = str(item.get(str_key)).strip()
        if item.get("obligation_kinds"):
            t_entry["obligation_kinds"] = [str(x).strip() for x in item["obligation_kinds"] if str(x).strip()]
        built_tasks.append(t_entry)

    # Auto-complete T000, optional T001 (holistic kickoff review), T998 (convergence), T999 (L3 acceptance)
    prefix_tasks: list[dict[str, Any]] = []
    if "T000" not in provided_ids:
        prefix_tasks.append({
            "id": "T000",
            "milestone": goal_id,
            "title": "Verify baseline environment and test suite",
            "context_files": [".agents/PLAYBOOK.md", *clean_refs],
            "bdd_criteria": ["Baseline protocol and project checks pass"],
            "status": "TODO",
            "depends_on": [],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": (
                f"{verify_signals.default_python_cmd()} .agents/scripts/proto.py check"
                if not ((repo_root / ".agents/.gitattributes").is_file() and not (repo_root / ".agents/scripts/proto.py").is_file())
                else "forge proto check"
            ),
        })
        provided_ids.add("T000")

    kickoff_gate_id = "T000"
    if acceptance_mode == "task":
        kickoff_gate_id = "T001"
        if "T001" not in provided_ids:
            prefix_tasks.append({
                "id": "T001",
                "milestone": goal_id,
                "title": "Holistic Goal kickoff quality review and acceptance baseline",
                "context_files": [f"{target_goal_rel}/GOAL.md", f"{target_goal_rel}/TASKS.yaml", *clean_refs],
                "write_scope": [
                    f"{target_goal_rel}/GOAL.md",
                    f"{target_goal_rel}/ACCEPTANCE.json",
                ],
                "bdd_criteria": [
                    "Independent reviewer verifies semantic completeness of user intent, specs, design, plan, and ACCEPTANCE.json"
                ],
                "status": "TODO",
                "depends_on": ["T000"],
                "fail_count": 0,
                "review_rounds": 0,
                "verify_cmd": (
                f"{verify_signals.default_python_cmd()} .agents/scripts/proto.py check"
                if not ((repo_root / ".agents/.gitattributes").is_file() and not (repo_root / ".agents/scripts/proto.py").is_file())
                else "forge proto check"
            ),
            })
            provided_ids.add("T001")

    for t in built_tasks:
        if t["id"] in {"T000", "T001", "T998", "T999"}:
            continue
        if not t["depends_on"]:
            t["depends_on"] = [kickoff_gate_id]
        elif acceptance_mode == "task" and t["depends_on"] == ["T000"]:
            t["depends_on"] = ["T001"]

    all_tasks = [*prefix_tasks, *built_tasks]
    depended_by_functional = {
        d
        for t in all_tasks
        if t["id"] not in {"T998", "T999"}
        for d in (t.get("depends_on") or [])
    }
    functional_leaves = [
        t["id"] for t in all_tasks
        if t["id"] not in {"T998", "T999"} and t["id"] not in depended_by_functional
    ] or [kickoff_gate_id]

    if "T998" not in provided_ids:
        default_hygiene_cmd = (
            f"{verify_signals.default_python_cmd()} .agents/scripts/hygiene_check.py --strict-contracts"
            if not ((repo_root / ".agents/.gitattributes").is_file() and not (repo_root / ".agents/scripts/hygiene_check.py").is_file())
            else "forge hygiene --strict-contracts"
        )
        explicit_t998_cmd = str(spec.get("t998_verify_cmd") or "").strip()
        if explicit_t998_cmd:
            t998_verify_cmd = explicit_t998_cmd
        else:
            common_product_cmds = {
                str(t.get("verify_cmd") or "").strip()
                for t in built_tasks
                if t["id"] not in {"T000", "T001", "T998", "T999"}
                and str(t.get("verify_cmd") or "").strip()
                and not auto_exec.is_hygiene_or_meta_verify_cmd(str(t.get("verify_cmd") or "").strip())
            }
            if len(common_product_cmds) == 1:
                only_cmd = next(iter(common_product_cmds))
                if auto_exec.verify_cmd_subsumes(only_cmd, default_hygiene_cmd):
                    t998_verify_cmd = only_cmd
                else:
                    t998_verify_cmd = f"{only_cmd} && {default_hygiene_cmd}"
            else:
                t998_verify_cmd = default_hygiene_cmd
        all_tasks.append({
            "id": "T998",
            "milestone": goal_id,
            "title": "Goal convergence audit, integration review, and repository hygiene",
            "context_files": [f"{target_goal_rel}/GOAL.md", *clean_refs],
            "bdd_criteria": [
                "Zero uncovered Goal gaps against specs and design (append remediation tasks if gaps exist)",
                "hygiene_check.py --strict-contracts passes",
            ],
            "status": "TODO",
            "depends_on": functional_leaves,
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": t998_verify_cmd,
        })
        provided_ids.add("T998")

    default_include_t999 = acceptance_mode != "none"
    include_t999 = bool(spec.get("include_t999", default_include_t999))
    if not include_t999 and acceptance_mode != "none" and "T999" not in provided_ids:
        print(
            f"[proto] FAIL: include_t999=false conflicts with acceptance_mode={acceptance_mode!r}. "
            "Set acceptance_mode='none' or keep T999 enabled."
        )
        return 1
    if include_t999 and "T999" not in provided_ids:
        all_tasks.append({
            "id": "T999",
            "milestone": goal_id,
            "title": "Validate the release candidate in the target environment",
            "context_files": [f"{target_goal_rel}/GOAL.md", ".agents/RELEASE-ACCEPTANCE.md", *clean_refs],
            "write_scope": [f"{target_goal_rel}/RELEASE.json"],
            "bdd_criteria": [
                "All applicable ACCEPTANCE.json obligations have candidate-bound OBSERVED/PASS evidence in RELEASE.json"
            ],
            "status": "TODO",
            "depends_on": ["T998"],
            "fail_count": 0,
            "review_rounds": 0,
            "verify_cmd": (
                f"{verify_signals.default_python_cmd()} .agents/scripts/proto.py check --require-release"
                if not ((repo_root / ".agents/.gitattributes").is_file() and not (repo_root / ".agents/scripts/proto.py").is_file())
                else "forge proto check --require-release"
            ),
        })

    # Validate DAG & dependencies before writing anything
    tmap = {t["id"]: t for t in all_tasks}
    for tid, t in tmap.items():
        for dep in t.get("depends_on") or []:
            if dep not in tmap:
                print(f"[proto] FAIL: Task {tid} depends on unknown task {dep!r}.")
                return 1
    if "T998" in tmap and "T998" in (tmap["T998"].get("depends_on") or []):
        print("[proto] FAIL: Task T998 must not depend on itself.")
        return 1
    if "T998" in tmap and "T999" in tmap:
        if "T999" in _PROTO._task_ancestors(tmap, "T998"):
            print("[proto] FAIL: Task T998 must not depend on T999 (T998 must precede T999).")
            return 1
        if "T998" not in _PROTO._task_ancestors(tmap, "T999"):
            tmap["T999"]["depends_on"] = [*list(tmap["T999"].get("depends_on") or []), "T998"]
    color: dict[str, int] = {}

    def _has_cycle(node: str) -> bool:
        color[node] = 1
        for dep in tmap[node].get("depends_on") or []:
            c = color.get(dep, 0)
            if c == 1 or (c == 0 and _has_cycle(dep)):
                return True
        color[node] = 2
        return False

    for tid in tmap:
        if color.get(tid, 0) == 0 and _has_cycle(tid):
            print(f"[proto] FAIL: Dependency cycle detected involving {tid}.")
            return 1

    overlaps = _find_concurrent_scope_overlaps(all_tasks)
    for ov in overlaps:
        prefix = "FAIL" if strict_disjoint else "WARN"
        print(f"[proto] {prefix}: Overlapping write_scope between concurrent tasks: {ov}")
    if overlaps and strict_disjoint:
        return 1

    # Render GOAL.md
    goal_lines = [
        f"# Goal {goal_id}: {title}",
        "",
        f"- **Goal Obligation Digest**: `{goal_obligation_digest}`",
        "",
    ]
    if clean_refs:
        goal_lines.append("## Authority Refs")
        goal_lines.append("")
        for ref in clean_refs:
            goal_lines.append(f"- [`{ref}`]({ref_rel_prefix}{ref})")
        goal_lines.append("")
    rel_spec = spec.get("release") if isinstance(spec.get("release"), dict) else {}
    delivery_intent = str(rel_spec.get("delivery_intent") or spec.get("delivery_intent") or "").strip()
    target_version = str(rel_spec.get("target_version") or spec.get("target_version") or "").strip()
    release_auth = str(rel_spec.get("release_authorization") or spec.get("release_authorization") or "").strip()
    if delivery_intent or target_version or release_auth:
        goal_lines.append("## Delivery & Release Intent")
        goal_lines.append("")
        if delivery_intent:
            goal_lines.append(f"- **Delivery Intent**: `{delivery_intent}`")
        if target_version:
            goal_lines.append(f"- **Planned Target Version**: `{target_version}`")
        if release_auth:
            goal_lines.append(f"- **Release Authorization**: `{release_auth}`")
        goal_lines.append("")
    goal_lines.append("## Acceptance Clauses")
    goal_lines.append("")
    for c in clauses:
        tags: list[str] = []
        if c.get("phase"):
            tags.append(f"[{str(c['phase']).upper()}]")
        env_val = str(c.get("environment") or "TARGET").upper()
        app_val = str(c.get("applicability") or "REQUIRED").upper()
        if env_val == "CONTROLLED":
            tags.append("[CONTROLLED]")
        if app_val == "NOT_APPLICABLE":
            tags.append("[NOT_APPLICABLE]")
        tag_str = (" " + " ".join(tags)) if tags else ""
        goal_lines.append(f"- **{c['id']}**{tag_str}: {c['text']}")
    anti_goals = [str(a).strip() for a in (spec.get("anti_goals") or []) if str(a).strip()]
    if anti_goals:
        goal_lines.extend(["", "## Anti-Goals", ""])
        for ag in anti_goals:
            goal_lines.append(f"- {ag}")
    goal_md = "\n".join(goal_lines) + "\n"

    tasks_yaml = _render_tasks_yaml(goal_id, all_tasks)
    bootstrap_acceptance: dict[str, Any] | None = None
    should_scaffold = acceptance_mode == "bootstrap" or (
        acceptance_mode == "task" and (scaffold_acceptance or bool(spec.get("scaffold_acceptance")))
    )
    if should_scaffold:
        bootstrap_acceptance = _build_acceptance_scaffold(goal_id, goal_obligation_digest, clauses)

    if dry_run:
        print(
            f"[proto] DRY-RUN: Would initialize Goal {goal_id} ({len(clauses)} clauses, {len(all_tasks)} tasks, "
            f"acceptance_mode={acceptance_mode}, lock={'unlocked' if unlock else 'halted'}, fencing_token={token})."
        )
        return 0

    had_lock = lock_path.is_file()
    orig_lock_bytes = lock_path.read_bytes() if had_lock else b""
    had_coord = coord_path.is_file()
    orig_coord_bytes = coord_path.read_bytes() if had_coord else b""
    had_current = current_dir.exists()
    state_status_label = "ACTIVE" if is_unified else ("unlocked" if unlock else "halted")
    with tempfile.TemporaryDirectory(prefix="forge-init-goal-backup-") as backup_root:
        backup_current = Path(backup_root) / "current"
        if had_current:
            shutil.copytree(current_dir, backup_current)
        try:
            current_dir.mkdir(parents=True, exist_ok=True)
            (current_dir / "GOAL.md").write_text(goal_md, encoding="utf-8")
            (current_dir / "TASKS.yaml").write_text(tasks_yaml, encoding="utf-8")
            (current_dir / "DECISIONS.md").write_text(f"# Decisions ({goal_id})\n", encoding="utf-8")
            (current_dir / "HANDOFF.md").write_text(
                f"# Handoff\n\n- Goal: `{goal_id}` — {title}\n"
                f"- Verified clauses: none yet\n"
                f"- Unverified clauses: {', '.join(c['id'] for c in clauses)}\n"
                f"- Next step: run `T000` baseline check"
                + (" then `T001` holistic kickoff quality review.\n" if acceptance_mode == "task" else ".\n"),
                encoding="utf-8",
            )
            (current_dir / "PROGRESS.jsonl").write_text(
                json.dumps(
                    {
                        "ts": _PROTO._format_iso_utc(now_utc),
                        "node": "init-goal",
                        "epoch": token,
                        "task_id": "T000",
                        "action": "bootstrap",
                        "commit": _PROTO._current_head_sha(repo_root) or "HEAD",
                        "verify_exit": 0,
                        "summary": f"initialize Goal {goal_id}",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            if bootstrap_acceptance is not None:
                (current_dir / "ACCEPTANCE.json").write_text(
                    json.dumps(bootstrap_acceptance, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )

            if is_unified:
                umbrella_raw = str(spec.get("umbrella_ref") or "").strip() or None
                coord["active_goals"][goal_id] = {
                    "goal_dir": target_goal_rel,
                    "status": "ACTIVE",
                    "umbrella_ref": umbrella_raw,
                }
                coord["fencing_token"] = token
                coordination.save_coordination(repo_root, coord)
            else:
                new_lock = {
                    "schema_version": 2,
                    "status": "unlocked" if unlock else "halted",
                    "owner": "",
                    "task_id": "",
                    "fencing_token": token,
                    "acquired_at": "",
                    "heartbeat_at": "",
                    "expire_at": "",
                }
                lock_path.write_text(json.dumps(new_lock, indent=2) + "\n", encoding="utf-8")

            post_errs = _PROTO.check_invariants(repo_root)
            if post_errs:
                raise RuntimeError("; ".join(post_errs))
        except Exception as exc:
            shutil.rmtree(current_dir, ignore_errors=True)
            if had_current and backup_current.exists():
                shutil.copytree(backup_current, current_dir)
            if is_unified:
                if had_coord:
                    coord_path.write_bytes(orig_coord_bytes)
            else:
                if had_lock:
                    lock_path.write_bytes(orig_lock_bytes)
                elif lock_path.exists():
                    lock_path.unlink()
            print(f"[proto] FAIL: init-goal rolled back cleanly after error: {exc}")
            return 1

    if write_commit_msg is not None:
        write_commit_msg.parent.mkdir(parents=True, exist_ok=True)
        write_commit_msg.write_text(
            f"chore: initialize Goal {goal_id} epoch {token}\n",
            encoding="utf-8",
        )
    from . import intent_control as _ic

    _raw_intent = str(spec.get("original_intent") or "").strip()
    _intent_ref = str(spec.get("intent_ref") or spec.get("controlled_ref") or "").strip()
    _intent_sens = bool(spec.get("intent_sensitive", False))
    if is_unified and (_raw_intent or _intent_ref):
        _ic.record_original_intent(
            repo_root,
            goal_id,
            raw_intent=_raw_intent,
            controlled_ref=_intent_ref,
            sensitive=_intent_sens,
            source_type=str(spec.get("intent_source_type") or ("file" if _intent_ref else "natural_language")),
            authorization_boundary=str(spec.get("authorization_boundary") or ""),
            must_preserve=list(spec.get("must_preserve") or []),
            delegated_decisions=list(spec.get("delegated_decisions") or []),
        )
    print(
        f"[proto] Initialized Goal {goal_id} ({len(clauses)} clauses, {len(all_tasks)} tasks, "
        f"acceptance_mode={acceptance_mode}, lock={state_status_label}, fencing_token={token})."
    )
    return 0

def detect_pre_claim_anomaly(repo_root: Path) -> dict[str, Any]:
    """Inspect `git status --porcelain=v1` (non-mutating) for uncommitted `.agents/lock.json` pre-claim anomalies."""
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain=v1"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return {
            "lock_dirty": False,
            "product_dirty": False,
            "dirty_files": [],
            "has_anomaly": False,
            "safe_auto_recoverable": False,
        }
    if proc.returncode != 0:
        return {
            "lock_dirty": False,
            "product_dirty": False,
            "dirty_files": [],
            "has_anomaly": False,
            "safe_auto_recoverable": False,
        }

    dirty_files: list[str] = []
    seen: set[str] = set()
    for raw_line in proc.stdout.splitlines():
        if not raw_line or len(raw_line) < 4:
            continue
        path_part = raw_line[3:].strip()
        if not path_part:
            continue
        candidates = path_part.split(" -> ") if " -> " in path_part else [path_part]
        for cand in candidates:
            cleaned = cand.strip()
            if len(cleaned) >= 2 and cleaned[0] == '"' and cleaned[-1] == '"':
                cleaned = cleaned[1:-1]
            cleaned = cleaned.replace("\\", "/")
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                dirty_files.append(cleaned)

    lock_rel = state_store.resolve_lock_rel(repo_root)
    lock_dirty = lock_rel in seen
    product_dirty = any(p != lock_rel for p in dirty_files)
    return {
        "lock_dirty": lock_dirty,
        "product_dirty": product_dirty,
        "dirty_files": dirty_files,
        "has_anomaly": lock_dirty,
        "safe_auto_recoverable": lock_dirty and not product_dirty,
    }

def cmd_recover_preclaim(
    repo_root: Path,
    *,
    workspace_mode: str = "same_workspace",
    as_json: bool = False,
    now: datetime | None = None,
) -> int:
    """Safely restore uncommitted `.agents/lock.json` from HEAD iff no other dirty files exist (same_workspace),
    or fetch remote authoritative state and emit cross-node CAS/fencing & side-effect guard context (cross_node)."""
    anomaly = detect_pre_claim_anomaly(repo_root)
    if workspace_mode == "cross_node":
        remote_state = auto_exec.fetch_remote_authoritative_state(repo_root, now=now)
        if not remote_state.get("ok"):
            fail_payload = {
                "recovered": False,
                "status": "remote_fetch_failed",
                "dirty_files": anomaly["dirty_files"],
                "pre_claim_anomaly": anomaly,
                "remote_fetched": bool(remote_state.get("remote_fetched", False)),
                "remote_ref": str(remote_state.get("remote_ref") or ""),
                "failure_classification": remote_state.get("failure_classification"),
                "reason": str(remote_state.get("error") or "Cross-node remote fetch failed."),
            }
            if as_json:
                print(json.dumps(fail_payload, ensure_ascii=False, indent=2))
            else:
                print(f"[proto] FAIL: CROSS_NODE remote fetch failed: {fail_payload['reason']}")
            return 1

        rec_model = auto_exec.build_recovery_context(
            workspace_mode="cross_node",
            anomaly=anomaly,
            remote_fencing_token=remote_state["remote_fencing_token"],
            remote_ref=remote_state["remote_ref"],
            remote_fetched=remote_state["remote_fetched"],
            remote_lock_status=remote_state["remote_lock_status"],
            remote_owner=remote_state["remote_owner"],
            remote_task=remote_state["remote_task"],
            remote_lease_expires_at=remote_state["remote_lease_expires_at"],
            lease_expired=remote_state["lease_expired"],
            can_attempt_cas_takeover=remote_state["can_attempt_cas_takeover"],
            unconfirmed_writebacks=remote_state["unconfirmed_writebacks"],
            side_effect_guard_blocked=remote_state["side_effect_guard_blocked"],
            block_blind_repost=remote_state["block_blind_repost"],
        )
        reason_parts = [
            "Cross-node recovery does not assume PID liveness or mutate another node's dirty workspace;",
            "use an isolated workspace, git fetch remote authoritative state, and compete via non-force CAS",
            "(proto.py lock --expected-epoch <remote_fencing_token>). Git fencing does NOT protect external APIs.",
        ]
        if remote_state["side_effect_guard_blocked"]:
            reason_parts.append(
                f"SIDE_EFFECT_GUARD_BLOCKED: {len(remote_state['unconfirmed_writebacks'])} unconfirmed "
                "writeback(s) found in remote .agents/project-state.json; blind external re-POST is forbidden "
                "until remote dedup/reconciliation completes."
            )
        payload = {
            "recovered": False,
            "status": "cross_node_cas_required",
            "dirty_files": anomaly["dirty_files"],
            "pre_claim_anomaly": anomaly,
            "remote_fetched": remote_state["remote_fetched"],
            "remote_ref": remote_state["remote_ref"],
            "remote_lock_status": remote_state["remote_lock_status"],
            "remote_fencing_token": remote_state["remote_fencing_token"],
            "remote_owner": remote_state["remote_owner"],
            "remote_task": remote_state["remote_task"],
            "remote_lease_expires_at": remote_state["remote_lease_expires_at"],
            "lease_expired": remote_state["lease_expired"],
            "can_attempt_cas_takeover": remote_state["can_attempt_cas_takeover"],
            "unconfirmed_writebacks": remote_state["unconfirmed_writebacks"],
            "side_effect_guard_blocked": remote_state["side_effect_guard_blocked"],
            "block_blind_repost": remote_state["block_blind_repost"],
            "recovery_model": rec_model,
            "reason": " ".join(reason_parts),
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] CROSS_NODE: {payload['reason']}")
        return 0

    lock_rel = state_store.resolve_lock_rel(repo_root)
    rec_model = auto_exec.build_recovery_context(workspace_mode="same_workspace", anomaly=anomaly)
    if not anomaly["lock_dirty"]:
        payload = {
            "recovered": False,
            "status": "clean",
            "dirty_files": anomaly["dirty_files"],
            "pre_claim_anomaly": anomaly,
            "recovery_model": rec_model,
            "reason": f"No uncommitted {lock_rel} pre-claim anomaly detected.",
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] OK: No uncommitted {lock_rel} pre-claim anomaly to recover.")
        return 0

    if anomaly["product_dirty"]:
        payload = {
            "recovered": False,
            "status": "refused",
            "dirty_files": anomaly["dirty_files"],
            "pre_claim_anomaly": anomaly,
            "recovery_model": rec_model,
            "reason": (
                f"Uncommitted product/other files present alongside {lock_rel}; "
                "refusing auto-recovery to avoid discarding uncommitted edits."
            ),
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(
                "[proto] REFUSED: Pre-claim recovery blocked because non-lock files are dirty: "
                + ", ".join(anomaly["dirty_files"])
            )
        return 1

    proc = subprocess.run(
        ["git", "checkout", "HEAD", "--", lock_rel],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or f"git checkout HEAD -- {lock_rel} failed").strip()
        payload = {
            "recovered": False,
            "status": "error",
            "dirty_files": anomaly["dirty_files"],
            "pre_claim_anomaly": anomaly,
            "reason": err,
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] FAIL: Could not restore {lock_rel} from HEAD: {err}")
        return 1

    after = detect_pre_claim_anomaly(repo_root)
    payload = {
        "recovered": True,
        "status": "recovered",
        "restored_file": lock_rel,
        "dirty_files": after["dirty_files"],
        "pre_claim_anomaly": after,
        "recovery_model": rec_model,
        "reason": f"Restored uncommitted {lock_rel} from HEAD.",
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[proto] OK: Restored uncommitted {lock_rel} from HEAD (pre-claim anomaly recovered).")
    return 0

def _estimate_avg_verify_seconds(repo_root: Path, goal_id: str | None = None) -> float | None:
    """Estimate average verify_cmd duration from recent verify-*.json receipts in the active goal evidence dir."""
    ev_dir = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id) / "evidence"
    if not ev_dir.is_dir():
        return None
    durations: list[float] = []
    for fp in sorted(ev_dir.glob("verify-*.json")):
        try:
            rec = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        for key in ("duration_seconds", "elapsed_seconds", "duration_s"):
            raw = rec.get(key)
            if isinstance(raw, (int, float)) and raw >= 0:
                durations.append(float(raw))
                break
    if not durations:
        return None
    return sum(durations) / len(durations)

def _build_next_action(
    repo_root: Path,
    *,
    project_action: str,
    execution_mode: str = "",
    reason: str = "",
    active_goal_id: str = "",
    expected_branch: str = "dev/auto-dev",
    task_id: str = "",
    owner: str = "",
    pre_claim_anomaly: dict[str, Any] | None = None,
    local_loop_running: bool = False,
    driver_managed: bool = False,
    runtime_resolution: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a self-contained next_action object for unfamiliar Agents and human users (U6-C3)."""
    state_layout = state_store.state_layout(repo_root)
    if local_loop_running:
        orch_mode = "external_loop"
    elif driver_managed:
        orch_mode = "driver_managed"
    elif execution_mode == "AUTO":
        orch_mode = "auto"
    else:
        orch_mode = "harness_session"

    from . import config_policy, verify_signals

    py_cmd = verify_signals.default_python_cmd()
    _na_prog = config_policy.resolve_program_runtime(repo_root, py_cmd=py_cmd)
    proto_cmd = _na_prog["proto_cmd"] or f"{py_cmd} .agents/scripts/proto.py"
    slot_owner = owner.strip() if owner.strip() else "<SLOT_ID>"

    if project_action == "WRONG_BRANCH":
        action = "SWITCH_BRANCH"
        cmd = f"git checkout {expected_branch}"
        act_reason = reason or f"Switch to integration branch {expected_branch} before running Forge commands."
    elif project_action == "STOP_REVOKED":
        action = "STOP_REVOKED"
        cmd = f"{proto_cmd} configure --resume --json"
        act_reason = reason or "Project operation is stopped or revoked; resume only when explicitly authorized."
    elif (
        isinstance(pre_claim_anomaly, dict)
        and pre_claim_anomaly.get("has_anomaly")
        and pre_claim_anomaly.get("safe_auto_recoverable")
    ):
        action = "RECOVER_PRECLAIM"
        cmd = f"{proto_cmd} recover-preclaim"
        act_reason = "Uncommitted coordination/lock file detected from a stalled pre-claim; recover safely before dispatching."
    elif execution_mode == "AUTO":
        action = "RUN_AUTO"
        cmd = f"{proto_cmd} run-auto --apply --json"
        act_reason = reason or "Deterministic AUTO action available without waking an LLM."
    elif project_action == "EXECUTE_SLICE":
        action = "DISPATCH_SLICE"
        cmd = f"{proto_cmd} dispatch --owner {slot_owner} --json"
        act_reason = reason or (f"Claim and execute slice {task_id}." if task_id else "Claim and execute the next ready slice.")
    elif project_action == "RELEASE_OR_RECOVER":
        action = "RELEASE_OR_RECOVER"
        cmd = f"{proto_cmd} check --require-release"
        act_reason = reason or "Goal is ready for release or recovery; verify release gates."
    elif project_action == "TRIAGE_AND_INIT_GOAL":
        action = "TRIAGE_AND_INIT_GOAL"
        cmd = f"{proto_cmd} discover-inputs --json"
        act_reason = reason or "Actionable inputs detected; discover, triage, and initialize the next Goal."
    elif project_action == "WAIT_ACTIVE_LEASE":
        action = "WAIT_ACTIVE_LEASE"
        cmd = f"{proto_cmd} status --json"
        act_reason = reason or "Active lease held by another worker; wait or re-check status."
    elif project_action == "BLOCKED_GOAL":
        action = "BLOCKED_GOAL"
        cmd = f"{proto_cmd} check"
        act_reason = reason or "Active Goal is blocked; inspect check diagnostics and unresolved blockers."
    elif project_action in {"STOP_GOAL_COMPLETED", "WAIT_FOR_WORK"}:
        action = project_action
        cmd = f"{proto_cmd} status --json"
        act_reason = reason or "No runnable work right now; await new Goal authorization or inputs."
    else:
        action = project_action or "CHECK_STATUS"
        cmd = f"{proto_cmd} check"
        act_reason = reason or "Inspect Forge state-machine invariants."

    rr = runtime_resolution if isinstance(runtime_resolution, dict) else {}
    control_plane = str(rr.get("control_plane") or "host_driver")
    worker_placeholder = owner.strip() if owner.strip() else "<WORKER_ID>"
    rr_driver_cmd = (
        str(rr.get("driver_command") or "")
        .replace("<SLOT_ID>", slot_owner)
        .replace("<WORKER_ID>", worker_placeholder)
    )
    entry_hint = ""
    if action == "DISPATCH_SLICE":
        driver_cmd = rr_driver_cmd or f"{proto_cmd} driver-begin --owner {slot_owner} --json"
    elif action in {"STOP_GOAL_COMPLETED", "WAIT_FOR_WORK"}:
        driver_cmd = f"{proto_cmd} init-goal --from-json <spec.json>"
        entry_hint = (
            "No active Goal is running. If the user authorized a new development objective, "
            f"run `{proto_cmd} init-goal --schema` for the spec template, "
            f"initialize a Forge Goal via `{proto_cmd} init-goal --from-json <spec.json>`, "
            "and re-run `project-decide --json` instead of bypassing Forge with ad-hoc coding."
        )
    else:
        driver_cmd = cmd

    return {
        "action": action,
        "recommended_command": cmd,
        "driver_command": driver_cmd,
        "control_plane": control_plane,
        "entry_hint": entry_hint,
        "reason": act_reason,
        "active_goal_id": str(active_goal_id or ""),
        "state_layout": state_layout,
        "orchestration_mode": orch_mode,
    }

def cmd_status(repo_root: Path, *, capabilities: set[str], as_json: bool) -> int:
    ok_branch, cur_branch, exp_branch = _PROTO.check_integration_branch(repo_root)
    lock, _ = _PROTO._load_lock_state(repo_root)
    tasks_path = _PROTO._resolve_goal_dir(repo_root) / "TASKS.yaml"
    tasks_doc = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8")) if tasks_path.is_file() else {"tasks": []}
    counts: dict[str, int] = {}
    for t in tasks_doc.get("tasks", []):
        st = str(t.get("status", "UNKNOWN"))
        counts[st] = counts.get(st, 0) + 1
    nxt = _PROTO.compute_next(repo_root, capabilities=capabilities)
    loop_running = _PROTO._is_local_loop_running(repo_root)
    anomaly = detect_pre_claim_anomaly(repo_root)
    goal_id = str(tasks_doc.get("goal_id", "") or lock.get("goal_id", "") or "")
    policy = _PROTO._load_project_policy(repo_root)
    if not ok_branch:
        st_proj_action = "WRONG_BRANCH"
        st_exec_mode = "STOP"
        st_reason = f"Current branch {cur_branch!r} != integration branch {exp_branch!r}."
    elif policy["explicit_stop"] or policy["authorization_revoked"]:
        st_proj_action = "STOP_REVOKED"
        st_exec_mode = "STOP"
        st_reason = "Project operation is stopped or authorization is revoked."
    elif nxt.get("decision") == "CLAIM":
        st_proj_action = "EXECUTE_SLICE"
        st_exec_mode = "AGENT"
        st_reason = f"Ready to execute {nxt.get('task_id', '')} ({nxt.get('mode', '')})."
    elif nxt.get("decision") in {"READY_TO_RELEASE", "RECOVER_RELEASE"}:
        st_proj_action = "RELEASE_OR_RECOVER"
        st_exec_mode = "AGENT"
        st_reason = str(nxt.get("reason") or "")
    elif nxt.get("decision") in {"BLOCKED_ALL", "SKIP_CAPABILITY"}:
        st_proj_action = "BLOCKED_GOAL"
        st_exec_mode = "STOP"
        st_reason = str(nxt.get("reason") or "")
    elif str(lock.get("status", "")) == "locked":
        st_proj_action = "WAIT_ACTIVE_LEASE"
        st_exec_mode = "AUTO" if anomaly.get("safe_auto_recoverable") else "STOP"
        st_reason = str(nxt.get("reason") or "")
    else:
        st_proj_action = "STOP_GOAL_COMPLETED"
        st_exec_mode = "STOP"
        st_reason = str(nxt.get("reason") or "")

    next_action = _build_next_action(
        repo_root,
        project_action=st_proj_action,
        execution_mode=st_exec_mode,
        reason=st_reason,
        active_goal_id=goal_id,
        expected_branch=exp_branch,
        task_id=str(nxt.get("task_id") or ""),
        pre_claim_anomaly=anomaly,
        local_loop_running=loop_running,
    )

    payload = {
        "branch": {
            "current": cur_branch,
            "expected": exp_branch,
            "ok": ok_branch,
        },
        "goal_id": goal_id,
        "lock": {
            "status": lock.get("status", "unknown"),
            "owner": lock.get("owner") or "",
            "task_id": lock.get("task_id") or "",
            "fencing_token": lock.get("fencing_token", 0),
            "expire_at": lock.get("expire_at") or "",
        },
        "tasks": counts,
        "next": nxt,
        "next_action": next_action,
        "local_loop_running": loop_running,
        "pre_claim_anomaly": anomaly,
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
        print(
            f"[forge:status] next_action={next_action['action']} | "
            f"recommended_command={next_action['recommended_command']}"
        )
        if anomaly["has_anomaly"]:
            if anomaly["safe_auto_recoverable"]:
                print(
                    "[forge:status] pre_claim_anomaly=true safe_auto_recoverable=true "
                    f"(uncommitted {coordination.COORDINATION_REL if coordination.is_unified_state(repo_root) else '.agents/lock.json'} only; run: {verify_signals.default_python_cmd()} .agents/scripts/proto.py recover-preclaim)"
                )
            else:
                print(
                    "[forge:status] pre_claim_anomaly=true safe_auto_recoverable=false "
                    f"dirty_files={anomaly['dirty_files']}"
                )
    return 0 if ok_branch else 1
