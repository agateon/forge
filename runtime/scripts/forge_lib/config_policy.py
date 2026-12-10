"""Configuration, project policy, verifiable config transaction, and capability probe helpers.

Extracted incrementally from `runtime/scripts/proto.py` (Forge v0.4.0 §3 & §10.1).
Stdlib-only, zero external dependencies. Never inspects environment variables for tokens/secrets.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

DEFAULT_CONFIG: dict[str, Any] = {
    "protocol": {
        "lease_minutes": 45,
        "max_fail_count": 3,
        "max_review_rounds": 2,
        "max_decisions_lines": 80,
        "doc_only_globs": ["*.md", "docs/**/*.md"],
        "protected_docs": [
            ".agents/current/GOAL.md",
            ".agents/current/ACCEPTANCE.json",
            ".agents/config.json",
            ".agents/project-state.json",
        ],
        "state_files_prefix": ".agents/current/",
    },
    "project_policy": {
        "mode": "single_goal",
        "authorization_revoked": False,
        "explicit_stop": False,
        "authorization_ref": "",
        "allowed_sources": ["design_doc", "github_issue", "pr_review"],
        "input_sources": {
            "design_globs": [],
            "external_feed": "",
            "writeback_sink": "",
        },
    },
}

VALID_PROJECT_MODES = {"single_goal", "bounded_continuous"}
MODE_ALIASES = {
    "single_goal": "single_goal",
    "continuous": "bounded_continuous",
    "bounded_continuous": "bounded_continuous",
}
GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
VALID_SOURCE_DISPOSITIONS = {
    "accepted_current",
    "queued_next",
    "rejected_duplicate",
    "rejected_invalid",
    "out_of_scope",
    "resolved",
}
VALID_WRITEBACK_STATES = {"pending", "completed", "failed"}
VALID_DELIVERY_STATES = {"merged", "released", "deployed"}


def load_config(repo_root: Path) -> dict[str, Any]:
    """Load `.agents/config.json` merged with safe `DEFAULT_CONFIG` defaults."""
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


def load_project_state(repo_root: Path) -> dict[str, Any]:
    """Load minimal `.agents/project-state.json` index (never duplicates full Issues/Tasks/locks)."""
    ps_path = repo_root / ".agents/project-state.json"
    default: dict[str, Any] = {
        "schema_version": 1,
        "authorization_ref": "",
        "last_completed_goal": "",
        "last_archived_goal": "",
        "sources": {},
        "pending_writebacks": [],
    }
    if not ps_path.is_file():
        return default
    raw = json.loads(ps_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return default
    merged = dict(default)
    merged.update(raw)
    if not isinstance(merged.get("sources"), dict):
        merged["sources"] = {}
    if not isinstance(merged.get("pending_writebacks"), list):
        merged["pending_writebacks"] = []
    return merged


def save_project_state(repo_root: Path, state: dict[str, Any]) -> Path:
    """Persist minimal `.agents/project-state.json` index."""
    ps_path = repo_root / ".agents/project-state.json"
    ps_path.parent.mkdir(parents=True, exist_ok=True)
    ps_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return ps_path


def load_project_policy(repo_root: Path) -> dict[str, Any]:
    """Load and normalize `project_policy` from `.agents/config.json`."""
    cfg = load_config(repo_root)
    raw = cfg.get("project_policy") or {}
    base = json.loads(json.dumps(DEFAULT_CONFIG["project_policy"]))
    if isinstance(raw, dict):
        for k, v in raw.items():
            if k == "input_sources" and isinstance(v, dict) and isinstance(base.get("input_sources"), dict):
                base["input_sources"].update(v)
            else:
                base[k] = v
    mode = str(base.get("mode", "single_goal")).strip()
    if mode not in VALID_PROJECT_MODES:
        mode = "single_goal"
    base["mode"] = mode
    base["authorization_revoked"] = bool(base.get("authorization_revoked", False))
    base["explicit_stop"] = bool(base.get("explicit_stop", False))
    base["authorization_ref"] = str(base.get("authorization_ref", "")).strip()
    allowed = base.get("allowed_sources")
    base["allowed_sources"] = [str(x).strip() for x in allowed if str(x).strip()] if isinstance(allowed, list) else []
    raw_sources = base.get("input_sources")
    merged_sources: dict[str, Any] = {
        "design_globs": [],
        "external_feed": "",
        "writeback_sink": "",
    }
    if isinstance(raw_sources, dict):
        merged_sources.update(raw_sources)
    raw_globs = merged_sources.get("design_globs")
    merged_sources["design_globs"] = (
        [str(x).strip() for x in raw_globs if str(x).strip()]
        if isinstance(raw_globs, list)
        else []
    )
    merged_sources["external_feed"] = str(merged_sources.get("external_feed") or "").strip()
    merged_sources["writeback_sink"] = str(merged_sources.get("writeback_sink") or "").strip()
    base["input_sources"] = merged_sources
    return base


def _read_install_identity(repo_root: Path) -> tuple[str, str | None]:
    ident_path = repo_root / ".agents/forge-install.json"
    if not ident_path.is_file():
        return "unknown", None
    try:
        data = json.loads(ident_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return str(data.get("version") or "unknown"), (
                str(data["commit_sha"]) if data.get("commit_sha") else None
            )
    except (OSError, ValueError):
        pass
    return "unknown", None


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def configure_project(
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
) -> tuple[int, dict[str, Any]]:
    """Validate and atomically update `.agents/config.json` `project_policy`, returning a setup receipt."""
    cfg_path = repo_root / ".agents/config.json"
    install_version, install_sha = _read_install_identity(repo_root)
    errors: list[str] = []
    warnings: list[str] = []

    if stop and resume:
        errors.append("Conflicting flags: --stop and --resume cannot be used together.")
    if revoke and resume:
        errors.append("Conflicting flags: --revoke and --resume cannot be used together.")

    normalized_mode: str | None = None
    if mode is not None:
        raw_mode = mode.strip()
        if raw_mode not in MODE_ALIASES:
            errors.append(
                f"Invalid --mode {mode!r}: expected one of 'single_goal', 'continuous', or 'bounded_continuous'."
            )
        else:
            normalized_mode = MODE_ALIASES[raw_mode]

    cleaned_repo: str | None = None
    if github_repo is not None:
        cleaned_repo = github_repo.strip()
        if not GITHUB_REPO_RE.match(cleaned_repo):
            errors.append(
                f"Invalid --github-repo {github_repo!r}: expected '<owner>/<repo>' format."
            )

    if max_goals is not None and max_goals < 1:
        errors.append(f"Invalid --max-goals {max_goals!r}: must be an integer >= 1.")

    raw_cfg: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                errors.append(".agents/config.json must contain a JSON object.")
            else:
                raw_cfg = loaded
        except (OSError, ValueError) as exc:
            errors.append(f"Failed to parse .agents/config.json: {exc}")

    # Normalize existing policy with safe defaults (never silently enabling continuous mode)
    existing_raw_policy = raw_cfg.get("project_policy")
    if existing_raw_policy is not None and not isinstance(existing_raw_policy, dict):
        errors.append(".agents/config.json field 'project_policy' must be an object.")
        existing_raw_policy = {}

    policy = json.loads(json.dumps(DEFAULT_CONFIG["project_policy"]))
    if isinstance(existing_raw_policy, dict):
        for k, v in existing_raw_policy.items():
            if k == "input_sources" and isinstance(v, dict) and isinstance(policy.get("input_sources"), dict):
                policy["input_sources"].update(v)
            else:
                policy[k] = v

    existing_mode = str(policy.get("mode", "single_goal")).strip()
    if existing_mode not in VALID_PROJECT_MODES:
        warnings.append(f"Unknown existing project_policy.mode {existing_mode!r}; normalized to 'single_goal'.")
        existing_mode = "single_goal"
    policy["mode"] = existing_mode
    policy["authorization_revoked"] = bool(policy.get("authorization_revoked", False))
    policy["explicit_stop"] = bool(policy.get("explicit_stop", False))
    policy["authorization_ref"] = str(policy.get("authorization_ref", "")).strip()
    allowed = policy.get("allowed_sources")
    policy["allowed_sources"] = (
        [str(x).strip() for x in allowed if str(x).strip()] if isinstance(allowed, list) else []
    )
    if not isinstance(policy.get("input_sources"), dict):
        policy["input_sources"] = json.loads(json.dumps(DEFAULT_CONFIG["project_policy"]["input_sources"]))

    # Apply requested transitions
    if normalized_mode is not None:
        policy["mode"] = normalized_mode

    if authorization_ref is not None:
        policy["authorization_ref"] = authorization_ref.strip()

    if cleaned_repo is not None:
        policy["input_sources"]["github_repo"] = cleaned_repo

    if enable_github:
        policy["input_sources"]["github_enabled"] = True
        for src in ("github_issue", "pr_review"):
            if src not in policy["allowed_sources"]:
                policy["allowed_sources"].append(src)

    if max_goals is not None:
        policy["max_goals"] = int(max_goals)

    if revoke:
        policy["authorization_revoked"] = True
        policy["explicit_stop"] = True
    elif stop:
        policy["explicit_stop"] = True
    elif resume:
        if policy["authorization_revoked"]:
            if authorization_ref and authorization_ref.strip():
                policy["authorization_revoked"] = False
                policy["explicit_stop"] = False
            else:
                errors.append(
                    "Authorization is revoked; --resume requires an explicit new --authorization-ref to re-authorize."
                )
        else:
            policy["explicit_stop"] = False

    if policy["mode"] == "bounded_continuous" and not policy["authorization_ref"]:
        warnings.append(
            "bounded_continuous mode has no authorization_ref set; pass --authorization-ref before unattended runs."
        )
    if policy["input_sources"].get("github_enabled") and not policy["input_sources"].get("github_repo"):
        warnings.append(
            "GitHub input discovery enabled without --github-repo; origin remote URL will be inferred at runtime."
        )

    if policy["authorization_revoked"]:
        effective_mode = "revoked"
    elif policy["explicit_stop"]:
        effective_mode = "stopped"
    else:
        effective_mode = str(policy["mode"])

    if errors:
        return 1, {
            "status": "error",
            "applied": False,
            "config_path": ".agents/config.json",
            "install_version": install_version,
            "install_sha": install_sha,
            "effective_mode": effective_mode,
            "policy": policy,
            "warnings": warnings,
            "errors": errors,
        }

    updated_cfg = dict(raw_cfg)
    if "protocol" not in updated_cfg or not isinstance(updated_cfg.get("protocol"), dict):
        updated_cfg["protocol"] = json.loads(json.dumps(DEFAULT_CONFIG["protocol"]))
    updated_cfg["project_policy"] = policy

    if not dry_run:
        _atomic_write_json(cfg_path, updated_cfg)

    return 0, {
        "status": "dry_run" if dry_run else "ok",
        "applied": not dry_run,
        "config_path": ".agents/config.json",
        "install_version": install_version,
        "install_sha": install_sha,
        "effective_mode": effective_mode,
        "policy": policy,
        "warnings": warnings,
        "errors": [],
    }


def _run_readonly(
    cmd: list[str],
    cwd: Path,
    *,
    timeout: float = 5.0,
) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def probe_capabilities(
    repo_root: Path,
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    check_remote: bool = True,
) -> dict[str, Any]:
    """Probe local host trigger & execution capabilities honestly (never inspects env tokens/secrets).

    Maps detected capabilities to Forge v0.4.0 §3.3 4-tier trigger model:
      - tier_1: program_event_driven (verified event workflow + forge-loop + gh CLI + CLI harness + git)
      - tier_2: program_scheduled (cron/systemd + forge-loop + CLI harness + git)
      - tier_3: agent_scheduled (program scheduler/workflow available without local CLI harness)
      - tier_4: interactive (no verified background programmatic trigger)
    """
    git_bin = which_fn("git") is not None
    in_repo = False
    has_origin = False
    if git_bin:
        res_in = _run_readonly(["git", "rev-parse", "--is-inside-work-tree"], repo_root)
        in_repo = bool(res_in and res_in.returncode == 0 and res_in.stdout.strip() == "true")
        if in_repo:
            res_orig = _run_readonly(["git", "remote", "get-url", "origin"], repo_root)
            has_origin = bool(res_orig and res_orig.returncode == 0 and res_orig.stdout.strip())

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 11)
    gh_available = which_fn("gh") is not None
    forge_loop_rel = ".agents/scripts/forge-loop.sh"
    forge_loop_available = (repo_root / forge_loop_rel).is_file()
    crontab_available = which_fn("crontab") is not None
    systemctl_available = which_fn("systemctl") is not None

    wf_dir = repo_root / ".github/workflows"
    wf_files = sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml"))) if wf_dir.is_dir() else []
    event_trigger_configured = False
    for wf in wf_files:
        try:
            txt = wf.read_text(encoding="utf-8")
            if ("issues:" in txt or "pull_request_review:" in txt) and "proto.py" in txt:
                event_trigger_configured = True
                break
        except OSError:
            continue

    cli_harnesses = [name for name in ("codex", "claude", "opencode") if which_fn(name) is not None]
    has_cli_harness = bool(cli_harnesses)
    has_scheduler = crontab_available or systemctl_available

    missing: list[str] = []
    if not git_bin:
        missing.append("git")
    elif not in_repo:
        missing.append("git_worktree")
    if not py_ok:
        missing.append("python>=3.11")
    if not forge_loop_available:
        missing.append("forge-loop.sh")
    if not gh_available:
        missing.append("gh_cli")
    if not has_cli_harness:
        missing.append("cli_harness(codex|claude|opencode)")
    if not has_scheduler:
        missing.append("program_scheduler(crontab|systemctl)")
    if not event_trigger_configured:
        missing.append("verified_event_trigger_workflow")

    if git_bin and in_repo and py_ok and forge_loop_available and gh_available and has_cli_harness and event_trigger_configured:
        tier = "tier_1"
        label = "program_event_driven"
        zero_idle = True
        degradation = "None — local prerequisites for Tier 1 program event-driven trigger detected (verify live delivery end-to-end)."
    elif git_bin and in_repo and py_ok and forge_loop_available and has_cli_harness and has_scheduler:
        tier = "tier_2"
        label = "program_scheduled"
        zero_idle = True
        degradation = "No verified Tier 1 event-trigger workflow; using Tier 2 program-scheduled trigger (cron/systemd + forge-loop.sh) with zero idle model cost."
    elif git_bin and in_repo and py_ok and forge_loop_available and (has_scheduler or bool(wf_files)):
        tier = "tier_3"
        label = "agent_scheduled"
        zero_idle = False
        degradation = "No local CLI harness binary detected; degrading to Tier 3 agent-scheduled mode (at least one platform wake per check; do not claim zero idle model cost)."
    else:
        tier = "tier_4"
        label = "interactive"
        zero_idle = False
        degradation = "No verified local programmatic scheduler or event trigger; degrading to Tier 4 interactive continuation (do not promise unattended background maintenance)."

    # Early §5.6 real-environment trigger & GitHub capability probe (honest AVAILABLE vs BLOCKED)
    scheduler_probe = (
        {"status": "AVAILABLE", "details": [n for n, ok in (("crontab", crontab_available), ("systemctl", systemctl_available)) if ok]}
        if has_scheduler
        else {"status": "BLOCKED", "blocker_reason": "Neither crontab nor systemctl is available in PATH."}
    )
    if not gh_available:
        gh_probe: dict[str, Any] = {"status": "BLOCKED", "blocker_reason": "gh CLI binary not found in PATH."}
    elif check_remote:
        gh_auth = _run_readonly(["gh", "auth", "status"], repo_root, timeout=5.0)
        if gh_auth is not None and gh_auth.returncode == 0:
            gh_probe = {"status": "AVAILABLE", "details": "gh CLI installed and authenticated"}
        else:
            gh_probe = {"status": "BLOCKED", "blocker_reason": "gh CLI installed but not authenticated (gh auth status failed)."}
    else:
        gh_probe = {"status": "AVAILABLE", "details": "gh CLI installed (remote auth check skipped)"}

    forge_loop_probe = (
        {"status": "AVAILABLE", "path": forge_loop_rel}
        if forge_loop_available
        else {"status": "BLOCKED", "blocker_reason": f"Missing {forge_loop_rel} in target repository."}
    )
    if not (git_bin and in_repo and has_origin):
        git_remote_probe: dict[str, Any] = {
            "status": "BLOCKED",
            "blocker_reason": "Not inside a Git worktree with an 'origin' remote.",
        }
    elif check_remote:
        ls_res = _run_readonly(["git", "ls-remote", "--exit-code", "origin", "HEAD"], repo_root, timeout=5.0)
        if ls_res is not None and ls_res.returncode == 0:
            git_remote_probe = {"status": "AVAILABLE", "details": "origin HEAD reachable via git ls-remote"}
        else:
            git_remote_probe = {"status": "BLOCKED", "blocker_reason": "git ls-remote origin HEAD failed or timed out."}
    else:
        git_remote_probe = {"status": "AVAILABLE", "details": "origin remote configured (network check skipped)"}

    cli_harness_probe = (
        {"status": "AVAILABLE", "details": cli_harnesses}
        if has_cli_harness
        else {"status": "BLOCKED", "blocker_reason": "No local CLI harness (codex, claude, opencode) found in PATH."}
    )

    s56_components = {
        "scheduler": scheduler_probe,
        "gh_cli": gh_probe,
        "forge_loop": forge_loop_probe,
        "git_remote": git_remote_probe,
        "cli_harness": cli_harness_probe,
    }
    s56_blockers = [
        {"component": comp, "blocker_reason": info["blocker_reason"]}
        for comp, info in s56_components.items()
        if info["status"] != "AVAILABLE"
    ]
    section_5_6_probe = {
        "overall_status": "AVAILABLE" if not s56_blockers else "BLOCKED",
        "components": s56_components,
        "blockers": s56_blockers,
    }

    return {
        "highest_supported_tier": tier,
        "tier_label": label,
        "zero_idle_model_cost": zero_idle,
        "capabilities": {
            "git": {"available": git_bin, "in_repo": in_repo, "has_origin": has_origin},
            "python": {"version": py_ver, "meets_minimum": py_ok},
            "gh_cli": {"available": gh_available},
            "forge_loop": {"available": forge_loop_available, "path": forge_loop_rel},
            "crontab": {"available": crontab_available},
            "systemctl": {"available": systemctl_available},
            "github_workflows": {
                "available": bool(wf_files),
                "event_trigger_configured": event_trigger_configured,
            },
            "cli_harnesses": {"available": cli_harnesses, "any": has_cli_harness},
        },
        "missing_capabilities": missing,
        "degradation_reason": degradation,
        "section_5_6_probe": section_5_6_probe,
    }
