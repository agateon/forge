"""Goal run/status/pause/stop/resume/revise command adapters."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from agateon_forge.cli.contracts import ForgeArgumentParser
from agateon_forge.domain.paths import (
    extract_repo_root_from_argv,
    has_repo_root_flag,
)
from agateon_forge.engine import goal_control
from agateon_forge.runners import bridge, version_guard


def handle_run(args: list[str], leading_root: str | None) -> int:
    parser = ForgeArgumentParser(
        prog="forge run",
        description="Unified one-command entrypoint: run an active Goal or autonomously initialize one from natural language / --input file.",
        json_mode="--json" in args,
        command="run",
    )
    parser.add_argument("prompt", nargs="*", help="Natural-language goal request (optional if an ACTIVE Goal exists).")
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--input", dest="input_file", default="", help="Path to a spec/prompt file.")
    parser.add_argument("--goal-id", default="", help="Explicit Goal ID (optional).")
    parser.add_argument("--harness", default="", help="Preferred harness (opencode, codex, claude, gemini, dsh).")
    parser.add_argument("--detach", action="store_true", help="Run in background with tracked PID and log file.")
    parser.add_argument("--sensitive", action="store_true", help="Store only a controlled ref in INTENT.json instead of raw text.")
    parser.add_argument("--max-rounds", type=int, default=None, help="Optional maximum loop rounds.")
    parser.add_argument("--dry-run", action="store_true", help="Resolve goal/harness/command without spawning execution.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(args)

    repo_root = Path(ns.repo_root).resolve()
    compat_rc = version_guard.enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    res = goal_control.run_user_goal(
        repo_root,
        prompt=" ".join(ns.prompt).strip(),
        input_file=ns.input_file,
        goal_id=ns.goal_id,
        harness=ns.harness,
        detach=bool(ns.detach),
        sensitive=bool(ns.sensitive),
        dry_run=bool(ns.dry_run),
        max_rounds=ns.max_rounds,
    )
    if ns.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"[forge run] status={res.get('status')} goal={res.get('goal_id', '')} ok={res.get('ok')}")
        if res.get("pid"):
            print(f"  pid={res['pid']} log={res.get('log_file', '')}")
        if res.get("error"):
            print(f"ERROR: {res['error']}", file=sys.stderr)
    return int(res.get("exit_code", 0 if res.get("ok") else 1))


def handle_user_status(args: list[str], leading_root: str | None) -> int:
    # Preserve backward compatibility for `forge status --brief` and legacy proto.py flags
    if "--brief" in args or "--format" in args:
        proto_args = ["status", *args]
        if leading_root and not has_repo_root_flag(proto_args):
            proto_args = ["--repo-root", leading_root, *proto_args]
        elif not has_repo_root_flag(proto_args):
            proto_args = ["--repo-root", os.getcwd(), *proto_args]
        repo_root = extract_repo_root_from_argv(proto_args, leading_root)
        compat_rc = version_guard.enforce_project_version_compat(repo_root, proto_args)
        if compat_rc is not None:
            return compat_rc
        proto_mod = bridge.load_proto_module()
        return int(proto_mod.main(proto_args))

    parser = ForgeArgumentParser(
        prog="forge status",
        description="Inspect active Goal status, control state, detached PID liveness, and manual Git changes.",
        json_mode="--json" in args,
        command="status",
    )
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--goal", dest="goal_id", default="", help="Optional Goal ID.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(args)

    repo_root = Path(ns.repo_root).resolve()
    compat_rc = version_guard.enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    res = goal_control.get_user_status(repo_root, goal_id=ns.goal_id or None)
    if ns.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"[forge status] status={res['status']} goal={res.get('goal_id') or '(none)'} "
            f"rev={res.get('goal_revision', 0)} fencing={res.get('fencing_token', 0)}"
        )
        det = res.get("detached") or {}
        if det.get("active"):
            print(f"  detached: pid={det.get('pid')} alive={det.get('alive')} log={det.get('log_file', '')}")
        mg = res.get("manual_git_changes") or {}
        if mg.get("detected"):
            print(
                f"  manual_git_changes: dirty={len(mg.get('dirty_files', []))} "
                f"commits={len(mg.get('commits_since_pause', []))}"
            )
        if res.get("remediation"):
            print(f"  next: {res['remediation']}")
    return 0 if res.get("ok") else 2


def handle_pause_stop(args: list[str], leading_root: str | None, *, mode: str) -> int:
    parser = ForgeArgumentParser(
        prog=f"forge {mode}",
        description=f"{mode.capitalize()} the active Goal: fence leases, terminate detached subprocesses, and leave Git ready for takeover.",
        json_mode="--json" in args,
        command=mode,
    )
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--goal", dest="goal_id", default="", help="Optional Goal ID.")
    parser.add_argument("--reason", default="", help="Optional pause/stop reason.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(args)

    repo_root = Path(ns.repo_root).resolve()
    compat_rc = version_guard.enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    res = goal_control.pause_or_stop_goal(
        repo_root,
        mode=mode,
        goal_id=ns.goal_id or None,
        reason=ns.reason,
    )
    if ns.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"[forge {mode}] status={res.get('status')} goal={res.get('goal_id', '')} "
            f"fencing={res.get('fencing_token', 0)}"
        )
        if res.get("error"):
            print(f"ERROR: {res['error']}", file=sys.stderr)
    return 0 if res.get("ok") else 2


def handle_resume(args: list[str], leading_root: str | None) -> int:
    parser = ForgeArgumentParser(
        prog="forge resume",
        description="Resume a paused/stopped Goal, detecting manual Git changes and flagging stale evidence.",
        json_mode="--json" in args,
        command="resume",
    )
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--goal", dest="goal_id", default="", help="Optional Goal ID.")
    parser.add_argument("--run", dest="run_now", action="store_true", help="Immediately invoke forge run after resuming.")
    parser.add_argument("--detach", action="store_true", help="Immediately spawn detached runner after resuming.")
    parser.add_argument("--harness", default="", help="Optional harness when combined with --run/--detach.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(args)

    repo_root = Path(ns.repo_root).resolve()
    compat_rc = version_guard.enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    res = goal_control.resume_goal(
        repo_root,
        goal_id=ns.goal_id or None,
        run_now=bool(ns.run_now),
        detach=bool(ns.detach),
        harness=ns.harness,
    )
    if ns.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"[forge resume] status={res.get('status')} goal={res.get('goal_id', '')} "
            f"manual_changes={res.get('manual_changes_detected', False)}"
        )
        if res.get("error"):
            print(f"ERROR: {res['error']}", file=sys.stderr)
    return 0 if res.get("ok") else 2


def handle_revise(args: list[str], leading_root: str | None) -> int:
    parser = ForgeArgumentParser(
        prog="forge revise",
        description="Inject a user correction into the active Goal, bumping goal_revision + fencing_token atomically.",
        json_mode="--json" in args,
        command="revise",
    )
    parser.add_argument("correction", nargs="+", help="Correction text to apply to the active Goal.")
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--goal", dest="goal_id", default="", help="Optional Goal ID.")
    parser.add_argument("--affected-task", action="append", default=[], help="Affected task ID (repeatable).")
    parser.add_argument("--invalidate-evidence", action="append", default=[], help="Evidence pattern to invalidate (repeatable).")
    parser.add_argument("--authorization-change", default="", help="Optional updated authorization boundary.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(args)

    repo_root = Path(ns.repo_root).resolve()
    compat_rc = version_guard.enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    res = goal_control.revise_user_goal(
        repo_root,
        correction=" ".join(ns.correction).strip(),
        goal_id=ns.goal_id or None,
        affected_tasks=ns.affected_task,
        invalidate_evidence=ns.invalidate_evidence,
        authorization_change=ns.authorization_change,
    )
    if ns.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"[forge revise] goal={res.get('goal_id', '')} rev={res.get('goal_revision', 0)} "
            f"fencing={res.get('fencing_token', 0)}"
        )
        if res.get("error"):
            print(f"ERROR: {res['error']}", file=sys.stderr)
    return 0 if res.get("ok") else 2
