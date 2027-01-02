"""Snapshot/progress, run-auto, configure, probe, review, metrics, research, driver-begin, and driver-settle."""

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
    from . import auto_exec, config_policy, coordination, hosting, research_evidence, state_store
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

_PROTO: Any = None


def bind_facade(facade: Any) -> None:
    global _PROTO
    _PROTO = facade


def _ensure_proto_bound() -> Any:
    global _PROTO
    if _PROTO is None:
        proto_path = Path(__file__).resolve().parents[1] / "proto.py"
        if proto_path.is_file():
            import importlib.util as _iu
            spec = _iu.spec_from_file_location("forge_proto_autobind", proto_path)
            if spec is not None and spec.loader is not None:
                mod = _iu.module_from_spec(spec)
                spec.loader.exec_module(mod)
    return _PROTO


def _f(name: str) -> Any:
    if _ensure_proto_bound() is None:
        raise RuntimeError(f"{__name__} facade not bound before accessing {name}")
    return getattr(_PROTO, name)


def _driver_local_tmp_dir(repo_root: Path) -> Path:
    """Return the configured repo-local temp directory excluded from product digests."""
    raw_tmp = ".tmp"
    try:
        cfg = config_policy.load_config(repo_root)
        paths_cfg = cfg.get("paths") if isinstance(cfg.get("paths"), dict) else {}
        configured = (
            (paths_cfg.get("local_tmp_dir") if isinstance(paths_cfg, dict) else None)
            or cfg.get("local_tmp_dir")
        )
        if isinstance(configured, str) and configured.strip():
            raw_tmp = configured.strip()
    except Exception:
        raw_tmp = ".tmp"
    raw = raw_tmp.replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return repo_root / ".tmp"
    norm = re.sub(r"^(?:\./)+", "", raw).rstrip("/")
    parts = [seg for seg in norm.split("/") if seg]
    if not norm or norm in {".", ".git"} or ".." in parts or parts[0] == ".git":
        norm = ".tmp"
    return repo_root / norm


@contextlib.contextmanager
def _driver_work_tmpdir(repo_root: Path, prefix: str):
    """Create a short-lived work directory without polluting the repo product tree.

    When the system temp directory falls back inside the repository (for example
    in a read-only sandbox where TMPDIR resolves to the working directory), an
    untracked temp directory would change product and verification-input digests
    between worktree verification and commit-bound validation.  In that case the
    temporary directory is placed under the configured, digest-excluded
    `local_tmp_dir` instead.
    """
    tmp_parent: Path | None = None
    try:
        candidate = Path(tempfile.gettempdir()).resolve()
        candidate.relative_to(repo_root.resolve())
    except ValueError:
        tmp_parent = None
    except (OSError, RuntimeError):
        tmp_parent = _driver_local_tmp_dir(repo_root)
    else:
        tmp_parent = _driver_local_tmp_dir(repo_root)

    tempdir: tempfile.TemporaryDirectory[str] | None = None
    if tmp_parent is None:
        try:
            tempdir = tempfile.TemporaryDirectory(prefix=prefix)
        except OSError:
            tempdir = None
    if tempdir is None:
        local_parent = tmp_parent or _driver_local_tmp_dir(repo_root)
        local_parent.mkdir(parents=True, exist_ok=True)
        tempdir = tempfile.TemporaryDirectory(prefix=prefix, dir=local_parent)
    try:
        yield Path(tempdir.name)
    finally:
        tempdir.cleanup()


def snapshot_state(repo_root: Path, *, ref: str = "") -> dict[str, Any]:
    """Capture deterministic snapshot of Git + protocol state for progress verification."""
    return auto_exec.snapshot_state(
        repo_root,
        parse_tasks_fn=_PROTO.parse_tasks_yaml,
        progress_entries_fn=_PROTO._progress_entries,
        load_project_state_fn=_PROTO.load_project_state,
        ref=ref,
    )

def verify_progress(
    repo_root: Path, *, before_json: str, require_remote: bool = False, task_id: str = "", owner: str = "",
) -> dict[str, Any]:
    """Verify committed protocol outcomes against the prior Git tree."""
    before = auto_exec.parse_before_snapshot(before_json)
    base = str(before.get("head_sha", ""))
    if not auto_exec.HEX_SHA_RE.fullmatch(base):
        raise ValueError("Before snapshot must name an existing Git commit.")
    head = snapshot_state(repo_root)["head_sha"]
    result = auto_exec.compare_snapshots(
        repo_root, snapshot_state(repo_root, ref=base), snapshot_state(repo_root, ref=head),
        require_remote=require_remote, task_id=task_id, owner=owner,
    )
    if not result["state_advanced"]:
        return result
    scope_errors = _PROTO.verify_diff(repo_root, base_ref=base, target_ref=head, task_id=task_id or None, strict_scope=bool(task_id))
    history_errors = _PROTO.verify_history(repo_root, base, head, require_reviewed_baseline=False)
    if scope_errors or history_errors:
        result.update(state_advanced=False, changes=[], reason="INVALID_PROTOCOL_PROGRESS", errors=scope_errors + history_errors)
    return result

def cmd_snapshot_state(repo_root: Path, *, as_json: bool = False) -> int:
    snap = auto_exec.public_snapshot(snapshot_state(repo_root))
    if as_json:
        print(json.dumps(snap, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] snapshot head={snap['head_sha'][:12] or '-'} epoch={snap['fencing_token']} "
            f"lock={snap['lock_status']} progress={snap['progress_count']} writebacks={snap['writeback_count']}"
        )
    return 0

def cmd_verify_progress(
    repo_root: Path,
    *,
    before_json: str,
    require_remote: bool = False,
    task_id: str = "",
    owner: str = "",
    as_json: bool = False,
) -> int:
    try:
        res = verify_progress(repo_root, before_json=before_json, require_remote=require_remote, task_id=task_id, owner=owner)
    except ValueError as exc:
        if as_json:
            print(json.dumps({"state_advanced": False, "reason": "INVALID_BEFORE_SNAPSHOT", "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] FAIL: {exc}")
        return 1
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["state_advanced"]:
            print(f"[proto] OK: STATE_ADVANCED ({', '.join(res['changes'])})")
        else:
            print("[proto] FAIL: NO_PROGRESS_EXIT_ZERO (no observable Git or protocol state advancement)")
    return 0 if res["state_advanced"] else 1

def cmd_run_auto(
    repo_root: Path,
    *,
    owner: str = "forge-auto",
    inputs_file: str | Path | None = None,
    fetch_github: bool | None = None,
    allow_any_branch: bool = False,
    dry_run: bool = False,
    apply: bool = False,
    push: bool = False,
    as_json: bool = False,
) -> int:
    effective_apply = bool(apply) and not bool(dry_run)
    rc, payload = auto_exec.run_auto_action(
        repo_root,
        owner=owner,
        inputs_file=inputs_file,
        fetch_github=fetch_github,
        allow_any_branch=allow_any_branch,
        apply=effective_apply,
        push=push,
        compute_project_decision_fn=_PROTO.compute_project_decision,
        detect_pre_claim_anomaly_fn=_PROTO.detect_pre_claim_anomaly,
        check_invariants_fn=_PROTO.check_invariants,
        cmd_recover_preclaim_fn=_PROTO.cmd_recover_preclaim,
        cmd_execute_writeback_fn=_PROTO.cmd_execute_writeback,
        cmd_archive_fn=_PROTO.cmd_archive,
        parse_tasks_fn=_PROTO.parse_tasks_yaml,
        progress_entries_fn=_PROTO._progress_entries,
        load_project_state_fn=_PROTO.load_project_state,
    )
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] run-auto mode={payload['execution_mode']} action={payload['action']} "
            f"executed={payload['executed']} state_advanced={payload['state_advanced']} {payload['reason']}"
        )
    return rc

def cmd_configure(
    repo_root: Path,
    *,
    mode: str | None = None,
    github_repo: str | None = None,
    enable_github: bool = False,
    authorization_ref: str | None = None,
    stop: bool = False,
    resume: bool = False,
    revoke: bool = False,
    max_goals: int | None = None,
    dry_run: bool = False,
    as_json: bool = False,
) -> int:
    rc, receipt = config_policy.configure_project(
        repo_root,
        mode=mode,
        github_repo=github_repo,
        enable_github=enable_github,
        authorization_ref=authorization_ref,
        stop=stop,
        resume=resume,
        revoke=revoke,
        max_goals=max_goals,
        dry_run=dry_run,
    )
    if as_json:
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
    else:
        if rc != 0:
            for err in receipt.get("errors", []):
                print(f"[proto] FAIL: {err}")
        else:
            print(
                f"[proto] configure status={receipt['status']} effective_mode={receipt['effective_mode']} "
                f"config={receipt['config_path']} warnings={len(receipt.get('warnings', []))}"
            )
            for warn in receipt.get("warnings", []):
                print(f"[proto] WARN: {warn}")
    return rc

def cmd_probe_capabilities(
    repo_root: Path,
    *,
    as_json: bool = False,
    check_remote: bool = True,
    verify_harness: bool = False,
) -> int:
    report = config_policy.probe_capabilities(
        repo_root,
        check_remote=check_remote,
        custom_harness_cmd=os.environ.get("FORGE_HARNESS_CMD", ""),
        verify_harness=verify_harness,
    )
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        s56 = report.get("section_5_6_probe", {})
        print(
            f"[proto] capabilities tier={report['highest_supported_tier']} ({report['tier_label']}) "
            f"zero_idle_model_cost={report['zero_idle_model_cost']} "
            f"s56={s56.get('overall_status', 'UNKNOWN')} "
            f"missing={','.join(report['missing_capabilities']) or 'none'}"
        )
        print(f"[proto] note: {report['degradation_reason']}")
    return 0

def _parse_review_findings(
    raw_findings: list[str] | None,
    findings_json: str | None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if findings_json:
        raw_text = findings_json.strip()
        cand = Path(raw_text)
        if not raw_text.startswith("[") and cand.is_file():
            raw_text = cand.read_text(encoding="utf-8")
        decoded = json.loads(raw_text)
        if not isinstance(decoded, list):
            raise ValueError("--findings-json must decode to a JSON array.")
        findings.extend(decoded)
    for item in raw_findings or []:
        s = item.strip()
        if not s:
            continue
        if s.startswith("{"):
            findings.append(json.loads(s))
        elif ":" in s:
            sev, msg = s.split(":", 1)
            findings.append({"severity": sev.strip(), "message": msg.strip()})
        else:
            raise ValueError(f"Invalid --finding {item!r}; expected 'SEVERITY:MESSAGE' or JSON object.")
    return findings

def _parse_quality_dimensions(
    raw_dimensions: list[str] | None,
    dimensions_json: str | None,
) -> dict[str, str] | None:
    dims: dict[str, str] = {}
    if dimensions_json:
        raw_text = dimensions_json.strip()
        cand = Path(raw_text)
        if not raw_text.startswith("{") and cand.is_file():
            raw_text = cand.read_text(encoding="utf-8")
        decoded = json.loads(raw_text)
        if not isinstance(decoded, dict):
            raise ValueError("--quality-dimensions-json must decode to a JSON object.")
        for k, v in decoded.items():
            dims[str(k).strip()] = str(v).strip()
    for item in raw_dimensions or []:
        s = item.strip()
        if not s:
            continue
        if "=" not in s:
            raise ValueError(f"Invalid --quality-dimension {item!r}; expected 'key=PASS|CONCERN|N/A'.")
        k, v = s.split("=", 1)
        dims[k.strip()] = v.strip()
    return auto_exec.normalize_quality_dimensions(dims) if dims else None

def cmd_record_review(
    repo_root: Path,
    *,
    task_id: str,
    node: str,
    commit: str,
    summary: str,
    raw_findings: list[str] | None = None,
    findings_json: str | None = None,
    required_obligations_passed: bool = True,
    raw_quality_dimensions: list[str] | None = None,
    quality_dimensions_json: str | None = None,
    goal_id: str | None = None,
    epoch: int | None = None,
    worker_session_id: str = "",
    isolation_mode: str = "",
    as_json: bool = False,
) -> int:
    try:
        findings = _parse_review_findings(raw_findings, findings_json)
        quality_dimensions = _parse_quality_dimensions(raw_quality_dimensions, quality_dimensions_json)
        if epoch is None:
            lock_view_rr, _ = _PROTO._load_lock_state(repo_root)
            epoch = int(lock_view_rr.get("fencing_token", 0) or 0) if isinstance(lock_view_rr, dict) else 0
        preview_grading = auto_exec.evaluate_review_findings(
            findings,
            required_obligations_passed=required_obligations_passed,
            quality_dimensions=quality_dimensions,
        )
        prog_p = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id) / "PROGRESS.jsonl"
        cur_sid = str(worker_session_id or "").strip()
        cur_iso = str(isolation_mode or "").strip().lower()
        if not preview_grading["blocking"]:
            if prog_p.is_file():
                for ev in reversed(_PROTO._progress_entries(prog_p.read_text(encoding="utf-8"))):
                    if ev.get("task_id") == task_id and ev.get("action") in {"implement", "review_fix"}:
                        last_author = str(ev.get("node") or "").strip()
                        if last_author and auto_exec.is_same_logical_owner(last_author, str(node).strip()):
                            raise ValueError(
                                f"Review independence violation on {task_id}: implementer {last_author!r} "
                                f"(logical base {auto_exec.canonical_base_owner(last_author)!r}) "
                                f"cannot self-approve review_pass as {str(node).strip()!r}."
                            )
                        last_sid = str(ev.get("worker_session_id") or "").strip()
                        if cur_sid and last_sid and cur_sid == last_sid:
                            raise ValueError(
                                f"SESSION_ISOLATION_VIOLATION on {task_id}: reviewer worker_session_id "
                                f"{cur_sid!r} matches implementer session."
                            )
                        break
        if coordination.is_unified_state(repo_root):
            action = "review_reject" if preview_grading["blocking"] else "review_pass"
            entry = {
                "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "node": node,
                "epoch": int(epoch),
                "task_id": task_id,
                "action": action,
                "commit": commit,
                "verify_exit": 1 if preview_grading["blocking"] else 0,
                "summary": summary,
                "review_grading": preview_grading,
            }
            if cur_sid:
                entry["worker_session_id"] = cur_sid
            if cur_iso:
                entry["isolation_mode"] = cur_iso
            prog_p.parent.mkdir(parents=True, exist_ok=True)
            existing = prog_p.read_text(encoding="utf-8") if prog_p.is_file() else ""
            prefix = "" if (not existing or existing.endswith("\n")) else "\n"
            with prog_p.open("a", encoding="utf-8") as fh:
                fh.write(prefix + json.dumps(entry, ensure_ascii=False) + "\n")
        else:
            entry = auto_exec.record_review_entry(
                repo_root,
                task_id=task_id,
                node=node,
                commit=commit,
                summary=summary,
                epoch=epoch,
                findings=findings,
                required_obligations_passed=required_obligations_passed,
                quality_dimensions=quality_dimensions,
                worker_session_id=cur_sid,
                isolation_mode=cur_iso,
            )
    except (ValueError, OSError) as exc:
        if as_json:
            print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] FAIL: {exc}")
        return 1

    grading = entry["review_grading"]
    if as_json:
        print(json.dumps(entry, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] record-review task={task_id} action={entry['action']} "
            f"verdict={grading['verdict']} blocking={grading['blocking']} "
            f"counts={grading['severity_counts']}"
        )
    return 0

def cmd_classify_failure(
    *,
    message: str,
    exit_code: int = 1,
    context: str = "",
    as_json: bool = False,
) -> int:
    res = auto_exec.classify_failure(message, exit_code=exit_code, context=context)
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] failure_class={res['failure_class']} retryable={res['retryable']} "
            f"max_retries={res['max_retries']} action={res['recommended_action']}"
        )
    return 0

def cmd_metrics(
    repo_root: Path,
    *,
    progress_file: str | Path | None = None,
    tasks_file: str | Path | None = None,
    driver_log: str | Path | None = None,
    as_json: bool = False,
) -> int:
    pfile = Path(progress_file) if progress_file else None
    if pfile is not None and not pfile.is_absolute():
        pfile = repo_root / pfile
    tfile = Path(tasks_file) if tasks_file else None
    if tfile is not None and not tfile.is_absolute():
        tfile = repo_root / tfile
    dlog = Path(driver_log) if driver_log else None
    if dlog is not None and not dlog.is_absolute():
        dlog = repo_root / dlog
    report = auto_exec.compute_metrics(
        repo_root,
        progress_file=pfile,
        tasks_file=tfile,
        driver_log=dlog,
        parse_tasks_fn=_PROTO.parse_tasks_yaml,
        progress_entries_fn=_PROTO._progress_entries,
        load_project_state_fn=_PROTO.load_project_state,
    )
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] metrics total_turns={report['total_turns']} auto_turns={report['auto_turns']} "
            f"agent_turns={report['agent_turns']} idle_wakes_avoided={report['idle_wakes_avoided']} "
            f"review_rounds={report['review_rounds_total']} tasks={report['tasks_done']}/{report['tasks_total']}"
        )
    return 0

def cmd_record_research(
    repo_root: Path,
    *,
    from_json: str,
    append_decision: bool = True,
    as_json: bool = False,
) -> int:
    raw = str(from_json).strip()
    path = Path(raw)
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"[proto] FAIL: Invalid JSON in {path}: {exc}")
            return 1
    else:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            print(f"[proto] FAIL: Research spec not found as file and invalid JSON string: {exc}")
            return 1
    try:
        res = research_evidence.record_research_evidence(
            repo_root,
            payload,
            append_decision=append_decision,
        )
    except ValueError as exc:
        print(f"[proto] FAIL: {exc}")
        return 1
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] Recorded research evidence {res['record_id']} -> {res['evidence_path']} "
            f"(offline_degraded={res['offline_degraded']}, decision_appended={res['decision_appended']})"
        )
    return 0

def cmd_check_research_freshness(
    repo_root: Path,
    *,
    record_id: str | None = None,
    platform_changes_raw: list[str] | None = None,
    counterexamples_json: str | None = None,
    network_status: str | None = None,
    fail_on_stale: bool = False,
    as_json: bool = False,
) -> int:
    platform_changes: dict[str, str] = {}
    for item in platform_changes_raw or []:
        if "=" not in item:
            print(f"[proto] FAIL: Invalid --platform-change {item!r} (expected key=value).")
            return 1
        k, v = item.split("=", 1)
        platform_changes[k.strip()] = v.strip()

    counterexamples: list[dict[str, Any]] = []
    if counterexamples_json:
        cpath = Path(counterexamples_json)
        try:
            raw_cx = json.loads(cpath.read_text(encoding="utf-8")) if cpath.is_file() else json.loads(counterexamples_json)
        except json.JSONDecodeError as exc:
            print(f"[proto] FAIL: Invalid --counterexample-json: {exc}")
            return 1
        if not isinstance(raw_cx, list):
            print("[proto] FAIL: --counterexample-json must decode to a JSON list.")
            return 1
        counterexamples = [x for x in raw_cx if isinstance(x, dict)]

    try:
        res = research_evidence.check_research_freshness(
            repo_root,
            record_id=record_id,
            platform_changes=platform_changes,
            counterexamples=counterexamples,
            network_status=network_status,
        )
    except ValueError as exc:
        print(f"[proto] FAIL: {exc}")
        return 1

    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        c = res["counts"]
        print(
            f"[proto] research-freshness status={res['status']} total={res['total_records']} "
            f"FRESH={c['FRESH']} STALE={c['STALE']} DEGRADED_OFFLINE={c['DEGRADED_OFFLINE']}"
        )
    if fail_on_stale and res["status"] == "STALE":
        return 1
    return 0

def cmd_validate_external_source(
    *,
    input_file: str | None = None,
    text: str | None = None,
    locator: str = "",
    trust_tier: str = "untrusted_external",
    as_json: bool = False,
) -> int:
    content = ""
    if input_file:
        p = Path(input_file)
        if not p.is_file():
            print(f"[proto] FAIL: External source file not found: {input_file}")
            return 1
        content = p.read_text(encoding="utf-8")
        if not locator:
            locator = str(p)
    elif text is not None:
        content = str(text)
    else:
        print("[proto] FAIL: Provide either --input-file or --text for validate-external-source.")
        return 1

    try:
        res = research_evidence.validate_external_source(
            content,
            source_locator=locator,
            trust_tier=trust_tier,
        )
    except ValueError as exc:
        print(f"[proto] FAIL: {exc}")
        return 1

    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] external-source verdict={res['verdict']} "
            f"rejected={len(res['rejected_directives'])} "
            f"unmatched_unverified={len(res['unmatched_unverified_lines'])} "
            f"verified_as_fact={res['verified_as_fact']} "
            f"authorization_granted={res['authorization_granted']}"
        )
    return 0

def _git_has_origin(repo_root: Path) -> bool:
    proc = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.returncode == 0 and bool(proc.stdout.strip())

def cmd_driver_begin(
    repo_root: Path,
    *,
    owner: str = "",
    harness: str = "generic",
    adapter: str = "",
    capabilities: set[str] | None = None,
    result_file: str = ".tmp/worker-result.json",
    no_sync: bool = False,
    no_push: bool = False,
    allow_any_branch: bool = False,
    host_driver: bool = False,
    driver_session_id: str = "",
    inline_prompt: bool = False,
    as_json: bool = False,
) -> int:
    """Deterministic low-friction Driver pre-slice compound command: sync -> dispatch -> lock -> commit -> push."""
    repo_root = Path(repo_root).resolve()
    caps = set(capabilities or ())

    def _emit(payload: dict[str, Any], code: int) -> int:
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            if payload.get("ok"):
                print(
                    f"[proto] driver-begin OK: action={payload.get('action')} "
                    f"task={payload.get('task_id') or '-'} owner={payload.get('owner') or '-'} "
                    f"epoch={payload.get('epoch', '')} commit={str(payload.get('commit_sha') or '')[:12]}"
                )
            else:
                print(f"[proto] driver-begin FAIL: {payload.get('reason') or payload.get('error') or payload}")
        return code

    if not allow_any_branch:
        br_ok, cur_br, exp_br = _PROTO.check_integration_branch(repo_root)
        if not br_ok:
            return _emit(
                {
                    "ok": False,
                    "action": "WRONG_BRANCH",
                    "decision": "WRONG_BRANCH",
                    "current_branch": cur_br,
                    "expected_branch": exp_br,
                    "reason": f"driver-begin refused on non-integration branch {cur_br!r} (expected {exp_br!r} or dev/goal/<goal_id>).",
                },
                1,
            )

    has_origin = _git_has_origin(repo_root)
    if not no_sync and has_origin:
        fetch_proc = subprocess.run(
            ["git", "fetch", "origin"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if fetch_proc.returncode != 0:
            return _emit(
                {"ok": False, "action": "ERROR", "reason": f"git fetch origin failed: {fetch_proc.stderr.strip()}"},
                1,
            )
        cur_br = _PROTO._current_branch(repo_root)
        if cur_br:
            rem_check = subprocess.run(
                ["git", "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{cur_br}"],
                cwd=repo_root,
                capture_output=True,
                check=False,
            )
            if rem_check.returncode == 0:
                pull_proc = subprocess.run(
                    ["git", "pull", "--ff-only", "origin", cur_br],
                    cwd=repo_root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                if pull_proc.returncode != 0:
                    return _emit(
                        {
                            "ok": False,
                            "action": "ERROR",
                            "reason": f"git pull --ff-only origin {cur_br} failed: {pull_proc.stderr.strip()}",
                        },
                        1,
                    )

    _ensure_proto_bound()
    plan = _PROTO.build_dispatch_plan(
        repo_root,
        owner=owner.strip() or "driver",
        harness=harness or "generic",
        adapter=adapter.strip(),
        capabilities=caps,
        allow_any_branch=allow_any_branch,
        fixed_owner=bool(owner.strip()),
        driver_managed=True,
    )
    action = str(plan.get("action") or "")
    project_action = str(plan.get("project_action") or "")
    decision = str(plan.get("decision") or "")

    if action != "DISPATCH" or project_action != "EXECUTE_SLICE":
        is_err = (
            action in {"WRONG_BRANCH", "ERROR"}
            or decision in {"WRONG_BRANCH", "ERROR"}
            or project_action in {"WRONG_BRANCH", "ERROR"}
        )
        return _emit(
            {
                "ok": not is_err,
                "action": action,
                "project_action": project_action,
                "decision": decision,
                "reason": str(plan.get("reason") or ""),
                "task_id": str(plan.get("task_id") or ""),
                "goal_id": str(plan.get("goal_id") or ""),
            },
            1 if is_err else 0,
        )

    cur_epoch = int(plan.get("expected_epoch") if plan.get("expected_epoch") is not None else (plan.get("fencing_token") or 0))
    task_id = str(plan.get("task_id") or "").strip()
    goal_id = str(plan.get("goal_id") or "").strip()
    mode = str(plan.get("mode") or decision).strip()
    worker_owner = str(plan.get("worker_owner") or owner or "").strip()

    pre_ec = plan.get("execution_contract") or {}
    pre_sp = pre_ec.get("session_policy") or {}
    pre_requires_fresh = bool(pre_sp.get("requires_fresh_independent_session", False))
    if pre_requires_fresh:
        raw_owner_arg = str(owner or "").strip()
        if not raw_owner_arg or raw_owner_arg.lower() == "driver":
            return _emit(
                {
                    "ok": False,
                    "action": "INDEPENDENT_WORKER_OWNER_REQUIRED",
                    "error_code": "INDEPENDENT_WORKER_OWNER_REQUIRED",
                    "decision": decision,
                    "mode": mode,
                    "task_id": task_id,
                    "goal_id": goal_id,
                    "reason": (
                        f"Evaluation boundary ({task_id}/{mode}) requires an explicit distinct "
                        "--owner <independent-worker-id> for a fresh independent session; "
                        "anonymous/default 'driver' owner is forbidden."
                    ),
                },
                1,
            )
        if mode.upper() == "REVIEW":
            prog_pre = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id or None) / "PROGRESS.jsonl"
            if prog_pre.is_file():
                for pev in reversed(_PROTO._progress_entries(prog_pre.read_text(encoding="utf-8"))):
                    if pev.get("task_id") == task_id and pev.get("action") in {"implement", "review_fix"}:
                        last_author = str(pev.get("node") or "").strip()
                        if last_author and auto_exec.is_same_logical_owner(last_author, worker_owner):
                            return _emit(
                                {
                                    "ok": False,
                                    "action": "SELF_REVIEW_FORBIDDEN",
                                    "error_code": "SELF_REVIEW_FORBIDDEN",
                                    "decision": decision,
                                    "mode": mode,
                                    "task_id": task_id,
                                    "goal_id": goal_id,
                                    "owner": worker_owner,
                                    "prior_implementer": last_author,
                                    "reason": (
                                        f"Self-review forbidden on {task_id}: requested reviewer {worker_owner!r} "
                                        f"shares identity with implementer {last_author!r}. "
                                        "Claim REVIEW with a distinct independent SubAgent/session owner."
                                    ),
                                },
                                1,
                            )
                        break

    pre_lock_head = _PROTO._current_head_sha(repo_root)
    goal_rel = _PROTO._resolve_goal_rel(repo_root, goal_id=goal_id or None).rstrip("/")
    tasks_rel = f"{goal_rel}/TASKS.yaml"
    lock_rel = state_store.resolve_lock_rel(repo_root)

    with _driver_work_tmpdir(repo_root, "forge-driver-begin-") as tmpdir:
        msg_path = Path(tmpdir) / "lock-msg.txt"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            lock_rc = _PROTO.cmd_lock(
                repo_root,
                owner=worker_owner,
                task_id=task_id,
                capabilities=caps,
                expected_epoch=cur_epoch,
                write_commit_msg=msg_path,
            )
        if lock_rc not in {0, 2}:
            return _emit(
                {
                    "ok": False,
                    "action": "LOCK_FAILED",
                    "decision": decision,
                    "task_id": task_id,
                    "goal_id": goal_id,
                    "reason": buf.getvalue().strip() or f"proto.py lock failed (exit={lock_rc})",
                },
                lock_rc,
            )

        commit_paths = [lock_rel]
        tasks_diff = subprocess.run(
            ["git", "status", "--porcelain", "--", tasks_rel],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if tasks_diff.returncode == 0 and tasks_diff.stdout.strip():
            commit_paths.append(tasks_rel)

        add_proc = subprocess.run(
            ["git", "add", "--", *commit_paths],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if add_proc.returncode != 0:
            return _emit(
                {"ok": False, "action": "ERROR", "reason": f"git add {commit_paths} failed: {add_proc.stderr.strip()}"},
                1,
            )
        commit_cmd = (
            ["git", "commit", "--only", "-F", str(msg_path), "--", *commit_paths]
            if msg_path.is_file() and msg_path.read_text(encoding="utf-8").strip()
            else ["git", "commit", "--only", "-m", f"chore: lock {task_id} for {worker_owner} epoch {cur_epoch + 1}", "--", *commit_paths]
        )
        commit_proc = subprocess.run(
            commit_cmd,
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if commit_proc.returncode != 0:
            return _emit(
                {
                    "ok": False,
                    "action": "ERROR",
                    "reason": f"git commit lock failed: {commit_proc.stderr.strip() or commit_proc.stdout.strip()}",
                },
                1,
            )

    commit_sha = _PROTO._current_head_sha(repo_root)

    pushed = False
    if not no_push and has_origin:
        push_proc = subprocess.run(
            ["git", "push", "origin", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if push_proc.returncode != 0:
            if pre_lock_head:
                subprocess.run(
                    ["git", "reset", "--hard", pre_lock_head],
                    cwd=repo_root,
                    capture_output=True,
                    check=False,
                )
            return _emit(
                {
                    "ok": False,
                    "action": "PUSH_FAILED",
                    "task_id": task_id,
                    "goal_id": goal_id,
                    "commit_sha": pre_lock_head or commit_sha,
                    "pushed": False,
                    "reason": f"git push origin HEAD failed: {push_proc.stderr.strip()}",
                },
                1,
            )
        pushed = True

    if lock_rc == 2:
        return _emit(
            {
                "ok": True,
                "action": "NO_DISPATCH",
                "project_action": "BLOCKED_GOAL",
                "decision": "BLOCKED_ALL",
                "reason": buf.getvalue().strip() or "Expired lease takeover blocked remaining task; released lock cleanly.",
                "task_id": "",
                "goal_id": goal_id,
                "commit_sha": commit_sha,
                "pushed": pushed,
            },
            0,
        )

    new_lock, _ = _PROTO._load_lock_state(repo_root)
    new_epoch = int(new_lock.get("fencing_token", cur_epoch + 1) or (cur_epoch + 1))

    ec = plan.get("execution_contract") or {}
    sp_full = ec.get("session_policy") or {}
    req_fresh = bool(sp_full.get("requires_fresh_independent_session", False))
    session_policy = {
        "session_reuse_allowed": bool(sp_full.get("session_reuse_allowed", False)),
        "requires_fresh_independent_session": req_fresh,
        "role": str(sp_full.get("role") or ec.get("role") or ""),
    }

    result_template = auto_exec.build_worker_result_template(
        mode=mode,
        decision=decision,
        task_id=task_id,
        owner=worker_owner,
        epoch=new_epoch,
        base_sha=commit_sha,
        host_driver=host_driver,
        requires_fresh_independent_session=req_fresh,
    )
    from . import intent_control as _ic_begin

    _cur_goal_rev = _ic_begin.get_current_goal_revision(repo_root, goal_id or "")
    result_template["goal_revision"] = _cur_goal_rev


    raw_worker_prompt = str(plan.get("worker_prompt") or "")
    if commit_sha and raw_worker_prompt:
        raw_worker_prompt = re.sub(
            r"(Base SHA:\s*)[0-9a-fA-F]{7,40}",
            rf"\g<1>{commit_sha}",
            raw_worker_prompt,
        )

    from . import verify_signals
    goal_rel_db = _PROTO._resolve_goal_rel(repo_root, goal_id=goal_id)
    goal_dir_db = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id)
    sig_cfg_db = verify_signals.get_signal_config(repo_root)
    if task_id == "T998":
        verify_warnings = verify_signals.load_goal_verify_warnings(repo_root, goal_dir_db)
    else:
        verify_warnings = verify_signals.load_task_verify_warnings(repo_root, goal_rel_db, task_id) if task_id else []
    blast_radius_files: list[str] = []
    goal_diff_anchor: dict[str, Any] | None = None
    if mode == "REVIEW" and task_id:
        blast_radius_files = verify_signals.resolve_task_blast_radius_files(
            repo_root, goal_dir_db, task_id, sig_cfg_db["high_blast_radius_globs"]
        )
    if task_id == "T998":
        default_br_db = str(config_policy.load_config(repo_root).get("default_branch") or "main")
        goal_diff_anchor = verify_signals.compute_goal_diff_anchor(
            repo_root, goal_dir_db, default_br_db, sig_cfg_db["high_blast_radius_globs"]
        )

    signal_lines: list[str] = []
    if verify_warnings:
        w_line = verify_signals.format_verify_warnings_line(verify_warnings)
        if w_line:
            signal_lines.append(w_line)
    if blast_radius_files:
        b_line = verify_signals.format_blast_radius_line(blast_radius_files)
        if b_line:
            signal_lines.append(b_line)
    if goal_diff_anchor:
        g_line = verify_signals.format_goal_diff_anchor_line(goal_diff_anchor)
        if g_line:
            signal_lines.append(g_line)
        g_br = goal_diff_anchor.get("blast_radius_files") or []
        if g_br and not blast_radius_files:
            gb_line = verify_signals.format_blast_radius_line(g_br)
            if gb_line:
                signal_lines.append(gb_line)
    if signal_lines and raw_worker_prompt:
        raw_worker_prompt = raw_worker_prompt.rstrip("\n") + "\n" + "\n".join(signal_lines)

    tmp_dir_db = repo_root / ".tmp"
    tmp_dir_db.mkdir(parents=True, exist_ok=True)
    prompt_rel = f".tmp/worker-prompt-{_PROTO._slug_token(task_id or 'slice')}-e{new_epoch}.md"
    (repo_root / prompt_rel).write_text(raw_worker_prompt + ("\n" if raw_worker_prompt and not raw_worker_prompt.endswith("\n") else ""), encoding="utf-8")

    eff_driver_sid = str(driver_session_id or os.environ.get("FORGE_DRIVER_SESSION_ID") or "").strip()
    slice_ctx_doc = {
        "schema_version": 1,
        "task_id": task_id,
        "goal_id": goal_id,
        "mode": mode,
        "owner": worker_owner,
        "epoch": new_epoch,
        "host_driver": bool(host_driver),
        "driver_session_id": eff_driver_sid,
        "requires_fresh_independent_session": req_fresh,
        "worker_prompt_file": prompt_rel,
    }
    (tmp_dir_db / "driver-slice-context.json").write_text(
        json.dumps(slice_ctx_doc, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    emitted_prompt = raw_worker_prompt if (not host_driver or inline_prompt) else ""
    payload_out: dict[str, Any] = {
        "ok": True,
        "action": action,
        "decision": decision,
        "mode": mode,
        "goal_id": goal_id,
        "task_id": task_id,
        "owner": worker_owner,
        "epoch": new_epoch,
        "base_sha": commit_sha,
        "result_file": str(result_file),
        "result_template": result_template,
        "session_policy": session_policy,
        "worker_prompt_file": prompt_rel,
        "worker_prompt": emitted_prompt,
        "host_driver": bool(host_driver),
        "commit_sha": commit_sha,
        "pushed": pushed,
    }
    if verify_warnings:
        payload_out["verify_warnings"] = verify_warnings
    if blast_radius_files:
        payload_out["blast_radius_files"] = blast_radius_files
    if goal_diff_anchor:
        payload_out["goal_diff_anchor"] = goal_diff_anchor
    if host_driver:
        payload_out["delegation_required"] = True
        if req_fresh:
            payload_out["delegation_instruction"] = (
                f"Evaluation boundary ({task_id}/{mode}): spawn a fresh independent SubAgent reading "
                f"{prompt_rel} and writing {result_file} with isolation_mode='fresh_subagent' and a "
                "unique worker_session_id. Do NOT execute or self-approve this slice in the Driver session."
            )
        else:
            payload_out["delegation_instruction"] = (
                f"Delegate {task_id}/{mode} to a Worker SubAgent reading {prompt_rel} and writing "
                f"{result_file} with its worker_session_id; keep the main session lightweight as Driver."
            )

    return _emit(payload_out, 0)

def cmd_driver_settle(
    repo_root: Path,
    *,
    result_file: str = ".tmp/worker-result.json",
    owner: str = "",
    expected_epoch: int | None = None,
    base_sha: str = "",
    goal_id: str | None = None,
    task_id: str | None = None,
    unit_mode: bool = False,
    no_verify: bool = False,
    no_push: bool = False,
    as_json: bool = False,
) -> int:
    """Deterministic low-friction Driver post-slice compound command: deliver-result -> verify-diff -> commit -> push."""
    repo_root = Path(repo_root).resolve()
    rf = Path(result_file)
    if not rf.is_absolute():
        rf = (repo_root / rf).resolve()

    def _emit(payload: dict[str, Any], code: int) -> int:
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            if payload.get("ok"):
                print(
                    f"[proto] driver-settle OK: task={payload.get('task_id')} "
                    f"verdict={payload.get('verdict')} commit={str(payload.get('commit_sha') or '')[:12]}"
                )
            else:
                errs = payload.get("errors") or [payload.get("reason") or "settlement failed"]
                print(f"[proto] driver-settle FAIL: {'; '.join(str(e) for e in errs)}")
        return code

    # Inspect active lock/lease before deliver-result to infer defaults & pre_settle_head
    lock_owner = ""
    lock_epoch: int | None = None
    lock_base_sha = ""
    if unit_mode and goal_id and task_id and coordination.is_unified_state(repo_root):
        coord_u = coordination._ensure_coord_defaults(coordination.load_coordination(repo_root))
        lobj = (coord_u.get("leases") or {}).get(f"{goal_id}/{task_id}")
        if isinstance(lobj, dict):
            lock_owner = str(lobj.get("owner") or "").strip()
            lock_epoch = int(lobj.get("lease_epoch", 0) or 0)
            lock_base_sha = str(lobj.get("base_sha") or "").strip()
    elif _PROTO._has_lock_state(repo_root):
        lock_v, _ = _PROTO._load_lock_state(repo_root)
        lock_owner = str(lock_v.get("owner") or "").strip()
        lock_epoch = int(lock_v.get("fencing_token", 0) or 0)
        lock_base_sha = str(lock_v.get("base_sha") or "").strip()

    head_proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    cur_head = head_proc.stdout.strip() if head_proc.returncode == 0 else ""
    pre_settle_head = str(base_sha or "").strip() or lock_base_sha or cur_head

    eff_owner = str(owner or "").strip() or lock_owner
    eff_epoch = expected_epoch if expected_epoch is not None else (lock_epoch if lock_epoch is not None else 0)

    # Allow result_file base_sha to match either cur_head (driver-begin lock commit) or lock_base_sha
    deliver_base_sha = str(base_sha or "").strip()
    if not deliver_base_sha and rf.is_file():
        try:
            _raw_payload = json.loads(rf.read_text(encoding="utf-8"))
            if isinstance(_raw_payload, dict):
                _pbase = str(_raw_payload.get("base_sha") or "").strip()
                if _pbase and cur_head and _pbase == cur_head:
                    deliver_base_sha = cur_head
        except (OSError, ValueError):
            pass

    # Check if result_file is an untracked file inside repo_root so we do not commit it
    rf_untracked_rel: str | None = None
    try:
        rf_rel = rf.relative_to(repo_root).as_posix()
        ls_proc = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", rf_rel],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if ls_proc.returncode != 0:
            rf_untracked_rel = rf_rel
    except ValueError:
        rf_untracked_rel = None

    # V6B1-C2 / V6B1R1-C3 (M4): Fail-closed revision concurrency guard at settle time
    _eff_gid_rev = str(goal_id or "").strip()
    _lease_claimed_rev: int | None = None
    _lease_has_rev_key = False
    _lease_rev_malformed = False
    if coordination.is_unified_state(repo_root):
        _c_rev = coordination.load_coordination(repo_root)
        if not _eff_gid_rev:
            for _g, _meta in (_c_rev.get("active_goals") or {}).items():
                if isinstance(_meta, dict) and str(_meta.get("status") or "").upper() == "ACTIVE":
                    _eff_gid_rev = str(_g)
                    break
        _eff_tid_rev = str(task_id or "").strip()
        for _luk, _lobj in (_c_rev.get("leases") or {}).items():
            if not isinstance(_lobj, dict):
                continue
            if str(_lobj.get("goal_id") or "") == _eff_gid_rev and (
                not _eff_tid_rev or str(_lobj.get("task_id") or "") == _eff_tid_rev
            ):
                if "claimed_goal_revision" in _lobj:
                    _lease_has_rev_key = True
                    _raw_lr = _lobj.get("claimed_goal_revision")
                    if _raw_lr is None or isinstance(_raw_lr, bool):
                        _lease_rev_malformed = True
                    else:
                        try:
                            _lease_claimed_rev = int(_raw_lr)
                        except (ValueError, TypeError):
                            _lease_rev_malformed = True
                break
    _claimed_rev: int | None = None
    _result_has_rev_key = False
    _result_rev_malformed = False
    if rf.is_file():
        try:
            _rp_rev = json.loads(rf.read_text(encoding="utf-8"))
            if isinstance(_rp_rev, dict) and "goal_revision" in _rp_rev:
                _result_has_rev_key = True
                _raw_rr = _rp_rev.get("goal_revision")
                if _raw_rr is None or isinstance(_raw_rr, bool):
                    _claimed_rev = None
                else:
                    try:
                        _claimed_rev = int(_raw_rr)
                    except (ValueError, TypeError):
                        _result_rev_malformed = True
        except (OSError, ValueError, TypeError):
            pass
    if _eff_gid_rev:
        from . import intent_control as _ic_settle

        _has_intent_contract = (
            _ic_settle.intent_path(repo_root, _eff_gid_rev).is_file()
            or _ic_settle.get_current_goal_revision(repo_root, _eff_gid_rev) > 1
        )
        # 1. Verify program-bound lease revision (fail-closed if key exists, including malformed values)
        if _lease_has_rev_key:
            if _lease_rev_malformed:
                return _emit(
                    {
                        "ok": False,
                        "error_code": "INVALID_LEASE_GOAL_REVISION",
                        "task_id": str(task_id or ""),
                        "goal_id": _eff_gid_rev,
                        "owner": eff_owner,
                        "epoch": eff_epoch,
                        "errors": ["INVALID_LEASE_GOAL_REVISION: Lease claimed_goal_revision is missing or non-integer."],
                    },
                    2,
                )
            _l_ok, _l_err, _l_meta = _ic_settle.check_revision_currency(
                repo_root, _eff_gid_rev, claimed_revision=_lease_claimed_rev, require_explicit=True
            )
            if not _l_ok:
                return _emit(
                    {
                        "ok": False,
                        "error_code": str(_l_meta.get("error_code") or "STALE_GOAL_REVISION"),
                        "task_id": str(task_id or ""),
                        "goal_id": _eff_gid_rev,
                        "owner": eff_owner,
                        "epoch": eff_epoch,
                        "errors": [_l_err],
                        **_l_meta,
                    },
                    2,
                )
        # 2. Verify result-declared revision (fail-closed when lease binds revision, INTENT.json exists, rev > 1, or key provided)
        if _result_rev_malformed:
            return _emit(
                {
                    "ok": False,
                    "error_code": "INVALID_GOAL_REVISION",
                    "task_id": str(task_id or ""),
                    "goal_id": _eff_gid_rev,
                    "owner": eff_owner,
                    "epoch": eff_epoch,
                    "errors": ["INVALID_GOAL_REVISION: Result goal_revision must be an integer."],
                },
                2,
            )
        if _has_intent_contract or _result_has_rev_key:
            _rev_ok, _rev_err, _rev_meta = _ic_settle.check_revision_currency(
                repo_root, _eff_gid_rev, claimed_revision=_claimed_rev, require_explicit=True
            )
            if not _rev_ok:
                return _emit(
                    {
                        "ok": False,
                        "error_code": str(_rev_meta.get("error_code") or "STALE_GOAL_REVISION"),
                        "task_id": str(task_id or ""),
                        "goal_id": _eff_gid_rev,
                        "owner": eff_owner,
                        "epoch": eff_epoch,
                        "errors": [_rev_err],
                        **_rev_meta,
                    },
                    2,
                )

    # Snapshot pre-settle authoritative protocol files for atomic rollback on failure (U6M7-C1)
    is_unified_settle = coordination.is_unified_state(repo_root)
    lock_rel_settle = coordination.COORDINATION_REL if is_unified_settle else ".agents/lock.json"
    eff_goal_dir_settle = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id)
    eff_goal_rel_settle = _PROTO._resolve_goal_rel(repo_root, goal_id=goal_id).rstrip("/")
    infer_tid_settle = str(task_id or "").strip()
    if not infer_tid_settle and _PROTO._has_lock_state(repo_root):
        try:
            _lv_s, _ = _PROTO._load_lock_state(repo_root)
            infer_tid_settle = str(_lv_s.get("task_id") or "").strip()
        except Exception:
            infer_tid_settle = ""

    auth_snapshot_rels: list[str] = [
        lock_rel_settle,
        f"{eff_goal_rel_settle}/TASKS.yaml",
        f"{eff_goal_rel_settle}/PROGRESS.jsonl",
        f"{eff_goal_rel_settle}/HANDOFF.md",
        f"{eff_goal_rel_settle}/RELEASE.json",
    ]
    if infer_tid_settle:
        auth_snapshot_rels.append(f"{eff_goal_rel_settle}/evidence/verify-{infer_tid_settle}.json")

    pre_settle_snapshot: dict[str, bytes | None] = {}
    for rel_p in auth_snapshot_rels:
        abs_p = repo_root / rel_p
        pre_settle_snapshot[rel_p] = abs_p.read_bytes() if abs_p.is_file() else None

    def _restore_pre_settle_protocol(staged_paths: list[str] | None = None) -> None:
        if staged_paths:
            subprocess.run(
                ["git", "reset", "--", *staged_paths],
                cwd=repo_root,
                capture_output=True,
                check=False,
            )
        for rel_p, raw_bytes in pre_settle_snapshot.items():
            abs_p = repo_root / rel_p
            if raw_bytes is None:
                if abs_p.is_file():
                    abs_p.unlink()
            else:
                abs_p.parent.mkdir(parents=True, exist_ok=True)
                abs_p.write_bytes(raw_bytes)

    ignored_untracked_out_of_scope: list[str] = []
    with _driver_work_tmpdir(repo_root, "forge-driver-settle-") as tmpdir:
        msg_path = Path(tmpdir) / "settle-msg.txt"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            deliv_rc = _PROTO.cmd_deliver_result(
                repo_root,
                result_file=rf,
                owner=eff_owner,
                expected_epoch=eff_epoch,
                base_sha=deliver_base_sha,
                unit_mode=unit_mode,
                goal_id=goal_id,
                task_id=task_id,
                run_verify=not no_verify,
                unlock=True,
                write_commit_msg=msg_path,
                as_json=True,
            )
        raw_deliv = buf.getvalue().strip()
        deliv_data: dict[str, Any] = {}
        if raw_deliv:
            try:
                parsed_d = json.loads(raw_deliv)
                if isinstance(parsed_d, dict):
                    deliv_data = parsed_d
            except ValueError:
                # cmd_deliver_result may emit [proto] lines from run-verify / unlock before JSON
                idx = raw_deliv.rfind("\n{")
                if idx == -1 and raw_deliv.startswith("{"):
                    idx = 0
                elif idx != -1:
                    idx += 1
                if idx != -1:
                    try:
                        parsed_d = json.loads(raw_deliv[idx:])
                        if isinstance(parsed_d, dict):
                            deliv_data = parsed_d
                    except ValueError:
                        deliv_data = {}
        if deliv_rc != 0:
            _restore_pre_settle_protocol()
            return _emit(
                {
                    "ok": False,
                    "task_id": deliv_data.get("task_id") or task_id or "",
                    "owner": eff_owner,
                    "epoch": eff_epoch,
                    "errors": deliv_data.get("errors") or [raw_deliv or f"deliver-result failed (exit={deliv_rc})"],
                },
                deliv_rc,
            )

        res_task_id = str(deliv_data.get("task_id") or task_id or "").strip()
        if pre_settle_head:
            ref_ok = subprocess.run(
                ["git", "rev-parse", "--verify", pre_settle_head],
                cwd=repo_root,
                capture_output=True,
                check=False,
            ).returncode == 0
            if ref_ok:
                diff_errors = _PROTO.verify_diff(
                    repo_root,
                    base_ref=pre_settle_head,
                    task_id=res_task_id or None,
                    require_verify_proof=not no_verify,
                )
                if diff_errors:
                    _restore_pre_settle_protocol()
                    return _emit(
                        {
                            "ok": False,
                            "task_id": res_task_id,
                            "owner": deliv_data.get("owner") or eff_owner,
                            "epoch": deliv_data.get("epoch", eff_epoch),
                            "errors": diff_errors,
                        },
                        1,
                    )

        # Scoped staging (replaces blind git add -A): authoritative settlement files + write_scope matches
        task_write_scope: list[str] = []
        tasks_p_s = eff_goal_dir_settle / "TASKS.yaml"
        if res_task_id and tasks_p_s.is_file():
            try:
                _parsed_s = _PROTO.parse_tasks_yaml(tasks_p_s.read_text(encoding="utf-8"))
                _t_obj_s = next((t for t in (_parsed_s.get("tasks") or []) if str(t.get("id") or "") == res_task_id), None)
                if isinstance(_t_obj_s, dict):
                    task_write_scope = [str(s).strip() for s in (_t_obj_s.get("write_scope") or []) if str(s).strip()]
            except Exception:
                task_write_scope = []

        auth_stage_set: set[str] = {
            lock_rel_settle,
            f"{eff_goal_rel_settle}/TASKS.yaml",
            f"{eff_goal_rel_settle}/PROGRESS.jsonl",
            f"{eff_goal_rel_settle}/HANDOFF.md",
        }
        if (eff_goal_dir_settle / "RELEASE.json").is_file():
            auth_stage_set.add(f"{eff_goal_rel_settle}/RELEASE.json")
        if res_task_id and (eff_goal_dir_settle / "evidence" / f"verify-{res_task_id}.json").is_file():
            auth_stage_set.add(f"{eff_goal_rel_settle}/evidence/verify-{res_task_id}.json")

        def _is_in_scoped_stage(rel_f: str, is_untracked: bool) -> bool:
            rel_norm = rel_f.replace("\\", "/")
            while rel_norm.startswith("./"):
                rel_norm = rel_norm[2:]
            rel_norm = rel_norm.lstrip("/")
            if rf_untracked_rel and rel_norm == rf_untracked_rel:
                return False
            if rel_norm in auth_stage_set:
                return True
            if rel_norm.startswith(f"{eff_goal_rel_settle}/evidence/"):
                return True
            if task_write_scope:
                return any(_PROTO._matches_glob(rel_norm, pat) for pat in task_write_scope)
            if is_untracked:
                # Never blindly sweep unrelated untracked files when write_scope is empty
                if "/__pycache__/" in f"/{rel_norm}" or rel_norm.endswith(".pyc") or rel_norm.startswith("build/"):
                    return False
                return False
            return True

        status_proc = subprocess.run(
            ["git", "status", "--porcelain", "-uall"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        paths_to_stage: list[str] = []
        for raw_ln in (status_proc.stdout or "").splitlines():
            if len(raw_ln) < 4:
                continue
            code_xy = raw_ln[:2]
            path_part = raw_ln[3:].strip()
            if " -> " in path_part:
                old_p, new_p = path_part.split(" -> ", 1)
                old_p = old_p.strip('"')
                new_p = new_p.strip('"')
                if _is_in_scoped_stage(new_p, False) or _is_in_scoped_stage(old_p, False):
                    paths_to_stage.extend([old_p, new_p])
                continue
            path_clean = path_part.strip('"')
            is_untracked = code_xy == "??"
            if _is_in_scoped_stage(path_clean, is_untracked):
                paths_to_stage.append(path_clean)
            elif is_untracked and not (rf_untracked_rel and path_clean == rf_untracked_rel):
                ignored_untracked_out_of_scope.append(path_clean)

        paths_to_stage = list(dict.fromkeys(paths_to_stage))
        if paths_to_stage:
            add_proc = subprocess.run(
                ["git", "add", "--", *paths_to_stage],
                cwd=repo_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if add_proc.returncode != 0:
                _restore_pre_settle_protocol(paths_to_stage)
                return _emit({"ok": False, "errors": [f"git add failed: {add_proc.stderr.strip()}"]}, 1)

        commit_cmd = (
            ["git", "commit", "-F", str(msg_path)]
            if msg_path.is_file() and msg_path.read_text(encoding="utf-8").strip()
            else ["git", "commit", "-m", f"forge(settle): {res_task_id} epoch {eff_epoch}"]
        )
        commit_proc = subprocess.run(
            commit_cmd,
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if commit_proc.returncode != 0:
            _restore_pre_settle_protocol(paths_to_stage)
            return _emit(
                {
                    "ok": False,
                    "task_id": res_task_id,
                    "errors": [f"git commit settle failed: {commit_proc.stderr.strip() or commit_proc.stdout.strip()}"],
                },
                1,
            )

    new_head_proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    commit_sha = new_head_proc.stdout.strip() if new_head_proc.returncode == 0 else ""

    pushed = False
    if not no_push and _git_has_origin(repo_root):
        push_proc = subprocess.run(
            ["git", "push", "origin", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if push_proc.returncode != 0:
            return _emit(
                {
                    "ok": False,
                    "task_id": res_task_id,
                    "commit_sha": commit_sha,
                    "pushed": False,
                    "errors": [f"git push origin HEAD failed: {push_proc.stderr.strip()}"],
                },
                1,
            )
        pushed = True

    next_hint: dict[str, Any] = {}
    try:
        nxt = _PROTO.compute_next(repo_root, capabilities=set())
        proj = _PROTO.compute_project_decision(repo_root, capabilities=set())
        next_hint = {
            "decision": str(nxt.get("decision") or ""),
            "task_id": str(nxt.get("task_id") or ""),
            "mode": str(nxt.get("mode") or ""),
            "project_action": str(proj.get("project_action") or ""),
        }
    except Exception:
        next_hint = {}

    settle_out: dict[str, Any] = {
        "ok": True,
        "task_id": res_task_id,
        "owner": str(deliv_data.get("owner") or eff_owner),
        "epoch": int(deliv_data.get("epoch", eff_epoch) or 0),
        "delivery_type": str(deliv_data.get("delivery_type") or ""),
        "verdict": str(deliv_data.get("verdict") or ""),
        "effective_verdict": str(deliv_data.get("effective_verdict") or deliv_data.get("verdict") or ""),
        "blocking": bool(deliv_data.get("blocking", False)),
        "unlocked": bool(deliv_data.get("unlocked", True)),
        "commit_sha": commit_sha,
        "pushed": pushed,
        "summary": str(deliv_data.get("summary") or ""),
        "ignored_untracked_out_of_scope": ignored_untracked_out_of_scope,
        "next_decision": next_hint,
    }
    if deliv_data.get("reconvergence_required"):
        settle_out["reconvergence_required"] = True
    if deliv_data.get("next_status"):
        settle_out["next_status"] = str(deliv_data["next_status"])
    return _emit(settle_out, 0)

def cmd_migrate_v05(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    dry_run: bool = False,
    as_json: bool = False,
) -> int:
    try:
        res = coordination.migrate_v048_to_v05(repo_root, goal_id=goal_id, dry_run=dry_run)
    except ValueError as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] FAIL: {exc}")
        return 1
    if as_json:
        print(json.dumps({"ok": True, **res}, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] migrate-v05 status={res['status']} goal_id={res['goal_id'] or '-'} "
            f"fencing_token={res['fencing_token']} coordination={res['coordination_path']}"
        )
    return 0

def cmd_verification_digest(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    task_id: str = "",
    trusted_controller_sha: str = "",
    env_fingerprint: str = "",
    dep_digests_json: str | None = None,
    ref: str = "",
    scope_paths_raw: str = "",
    shared_contract_paths_raw: str = "",
    as_json: bool = False,
) -> int:
    dep_digests: Any = []
    if dep_digests_json:
        try:
            dep_digests = json.loads(dep_digests_json)
        except json.JSONDecodeError as exc:
            print(f"[proto] FAIL: Invalid --dep-digests-json: {exc}")
            return 1
    scope_paths = _PROTO._parse_csv_items(scope_paths_raw) if scope_paths_raw.strip() else None
    shared_paths = _PROTO._parse_csv_items(shared_contract_paths_raw) if shared_contract_paths_raw.strip() else None
    res = coordination.compute_repo_verification_input_digest(
        repo_root,
        goal_id=goal_id,
        task_id=task_id,
        trusted_controller_sha=trusted_controller_sha,
        env_fingerprint=env_fingerprint,
        dep_digests=dep_digests,
        ref=ref,
        scope_paths=scope_paths,
        shared_contract_paths=shared_paths,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] verification_input_digest={res['verification_input_digest']} "
            f"goal_dir={res['goal_dir']} task_id={res['task_id'] or '-'}"
        )
    return 0

def _load_json_arg(raw: str) -> Any:
    """Load JSON from a file path if it exists, otherwise parse inline JSON."""
    s = str(raw or "").strip()
    if not s:
        raise ValueError("Empty JSON argument.")
    p = Path(s)
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return json.loads(s)

def cmd_check_ensemble(
    repo_root: Path,
    *,
    from_json: str,
    use_repo_resources: bool = False,
    owner: str = "",
    as_json: bool = False,
) -> int:
    try:
        spec = _load_json_arg(from_json)
        if not isinstance(spec, dict):
            raise ValueError("Ensemble spec must be a JSON object.")
    except (OSError, ValueError) as exc:
        if as_json:
            print(json.dumps({"ok": False, "admitted": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] FAIL: {exc}")
        return 1

    res = coordination.admit_capability_ensemble(
        spec.get("required_predicates", {}),
        spec.get("participants", []),
        spec.get("handoff_edges", []),
        held_resources=spec.get("held_resources"),
        requester_owner=owner or str(spec.get("requester_owner") or ""),
        repo_root=repo_root if (use_repo_resources or spec.get("use_repo_resources")) else None,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] check-ensemble status={res['status']} reason={res['reason']} "
            f"participants={','.join(res['used_participants']) or '-'}"
        )
    return 0 if res["admitted"] else 1

def cmd_verify_artifact(
    repo_root: Path,
    *,
    from_json: str,
    phase: str = "acceptance",
    candidate_sha: str = "",
    run_id: str = "",
    run_attempt: int | None = None,
    env_fingerprint: str = "",
    sealed: bool | None = None,
    as_json: bool = False,
) -> int:
    try:
        evidence = _load_json_arg(from_json)
        if not isinstance(evidence, dict):
            raise ValueError("Artifact evidence spec must be a JSON object.")
    except (OSError, ValueError) as exc:
        if as_json:
            print(json.dumps({"ok": False, "verdict": "FAIL", "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] FAIL: {exc}")
        return 1

    res = coordination.verify_evidence_artifact(
        repo_root,
        evidence,
        phase=phase,
        expected_candidate_sha=candidate_sha,
        expected_run_id=run_id,
        expected_run_attempt=run_attempt,
        expected_env_fingerprint=env_fingerprint,
        sealed=sealed,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] verify-artifact phase={res['phase']} verdict={res['verdict']} "
            f"reason={res['reason']}"
        )
    return 0 if res["ok"] else 1

def cmd_record_run_handle(
    repo_root: Path,
    *,
    from_json: str | None = None,
    handle_id: str = "",
    branch: str = "",
    commit_sha: str = "",
    provider: str = "ci_runner",
    run_id: str = "",
    run_attempt: int = 1,
    workflow_ref: str = "",
    env_fingerprint: str = "",
    summary: str = "",
    goal_id: str = "",
    task_id: str = "",
    as_json: bool = False,
) -> int:
    try:
        if from_json:
            payload = _load_json_arg(from_json)
            if not isinstance(payload, dict):
                raise ValueError("Run handle spec must be a JSON object.")
        else:
            payload = {
                "handle_id": handle_id,
                "branch": branch,
                "commit_sha": commit_sha,
                "source_provider": provider,
                "run_id": run_id,
                "run_attempt": run_attempt,
                "workflow_ref": workflow_ref,
                "env_fingerprint": env_fingerprint,
                "summary": summary,
                "goal_id": goal_id,
                "task_id": task_id,
            }
        res = coordination.record_run_handle(repo_root, payload)
    except (OSError, ValueError) as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] FAIL: {exc}")
        return 1

    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] record-run-handle handle_id={res['handle_id']} "
            f"path={res['path']} lease=none"
        )
    return 0

def cmd_list_run_handles(
    repo_root: Path,
    *,
    handle_id: str | None = None,
    branch: str | None = None,
    run_id: str | None = None,
    as_json: bool = False,
) -> int:
    try:
        handles = coordination.load_run_handles(
            repo_root,
            handle_id=handle_id,
            branch=branch,
            run_id=run_id,
        )
    except ValueError as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc), "handles": []}, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] FAIL: {exc}")
        return 1

    payload = {"ok": True, "count": len(handles), "handles": handles}
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[proto] list-run-handles count={len(handles)}")
        for h in handles:
            print(f"  - {h.get('handle_id')} branch={h.get('branch')} run_id={h.get('run_id')}")
    return 0

def cmd_check_breaker(
    *,
    from_json: str,
    max_cost_units: float | None = None,
    max_wall_seconds: float | None = None,
    as_json: bool = False,
) -> int:
    try:
        spec = _load_json_arg(from_json)
        if not isinstance(spec, dict):
            raise ValueError("Circuit breaker spec must be a JSON object.")
    except (OSError, ValueError) as exc:
        if as_json:
            print(json.dumps({"ok": False, "status": "TRIPPED", "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[proto] FAIL: {exc}")
        return 1

    res = coordination.evaluate_adaptive_circuit_breaker(
        spec.get("attempts", []),
        budgets=spec.get("budgets"),
        max_cost_units=max_cost_units if max_cost_units is not None else spec.get("max_cost_units"),
        max_wall_seconds=max_wall_seconds if max_wall_seconds is not None else spec.get("max_wall_seconds"),
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] check-breaker status={res['status']} reason={res['reason']} "
            f"round={res['round']} action={res['action']}"
        )
    return 0 if not res["tripped"] else 1
