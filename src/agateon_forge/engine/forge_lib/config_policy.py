"""Configuration, project policy, verifiable config transaction, and capability probe helpers.

Extracted incrementally from `runtime/scripts/proto.py` (Forge v0.4.0 §3 & §10.1).
Stdlib-only, zero external dependencies. Never inspects environment variables for tokens/secrets.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

DEFAULT_CONFIG: dict[str, Any] = {
    "schema_version": 1,
    "project_name": "YourProject",
    "default_branch": "main",
    "integration_branch": "dev/auto-dev",
    "integration_branch_patterns": ["dev/goal/*"],
    "local_tmp_dir": ".tmp",
    "protocol": {
        "lease_minutes": 45,
        "max_fail_count": 3,
        "max_review_rounds": 2,
        "max_decisions_lines": 80,
        "doc_only_globs": ["*.md", "docs/**/*.md"],
        "protected_docs": [
            ".agents/goals/*/GOAL.md",
            ".agents/goals/*/ACCEPTANCE.json",
            ".agents/current/GOAL.md",
            ".agents/current/ACCEPTANCE.json",
            ".agents/config.json",
            ".agents/project-state.json",
        ],
        "state_files_prefix": ".agents/goals/",
        "default_adapter": "",
        "verify_warning_patterns": [
            r"(?i)^\s*WARN(?:ING)?[:\s\[]",
            r"^\s*\(!\)\s+",
            r"(?i)is dynamically imported by .* but also statically imported by",
            r"(?i)Some chunks are larger than",
            r"(?i)DeprecationWarning:",
        ],
        "fail_on_warning_patterns": [],
        "high_blast_radius_globs": [
            "**/pyproject.toml",
            "**/package.json",
            "**/Cargo.toml",
            "**/go.mod",
            "**/Dockerfile*",
            "**/docker-compose*.yml",
            "**/docker-compose*.yaml",
            "**/vite.config.*",
            "**/webpack.config.*",
            "**/rollup.config.*",
            "**/next.config.*",
            "**/nuxt.config.*",
            "**/router.*",
            ".github/workflows/**",
        ],
        "invariant_cmds": [],
        "invariant_timeout_seconds": 300,
    },
    "hygiene": {
        "stale_patterns": [],
        "ignore_globs": [],
        "standard_entrypoints": [
            "README.md",
            "AGENTS.md",
            "CLAUDE.md",
            ".agents/PROTOCOL.md",
            ".agents/PLAYBOOK.md",
            ".agents/skills/autodev-protocol/SKILL.md",
        ],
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
            "github_enabled": False,
            "github_repo": "",
        },
    },
}


def build_default_config(
    project_name: str | None = None,
    *,
    install_mode: str | None = None,
    forge_version: str | None = None,
) -> dict[str, Any]:
    """Return a fresh deep copy of the single authoritative DEFAULT_CONFIG."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if project_name and str(project_name).strip():
        cfg["project_name"] = str(project_name).strip()
    if install_mode and str(install_mode).strip():
        cfg["install_mode"] = str(install_mode).strip().lower()
    if forge_version and str(forge_version).strip():
        cfg["forge_version"] = str(forge_version).strip()
    return cfg


def render_default_config_json(
    project_name: str | None = None,
    *,
    install_mode: str | None = None,
    forge_version: str | None = None,
) -> str:
    """Serialize the single authoritative DEFAULT_CONFIG as formatted JSON."""
    return (
        json.dumps(
            build_default_config(
                project_name=project_name,
                install_mode=install_mode,
                forge_version=forge_version,
            ),
            indent=2,
        )
        + "\n"
    )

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
    "needs_clarification",
    "rejected_duplicate",
    "rejected_invalid",
    "out_of_scope",
    "resolved",
}
VALID_WRITEBACK_STATES = {"pending", "completed", "failed"}
VALID_DELIVERY_STATES = {"merged", "released", "deployed"}


def get_allowed_integration_branches(cfg: dict[str, Any]) -> list[str]:
    """Return normalized ordered list of allowed integration branches from config."""
    primary = str(cfg.get("integration_branch") or "dev/auto-dev").strip()
    raw_list = cfg.get("integration_branches")
    allowed: list[str] = []
    if isinstance(raw_list, list):
        for item in raw_list:
            name = str(item or "").strip()
            if name and name not in allowed:
                allowed.append(name)
    if primary and primary not in allowed:
        allowed.insert(0, primary)
    return allowed


GOAL_BRANCH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def get_integration_branch_patterns(cfg: dict[str, Any]) -> list[str]:
    """Return normalized list of on-demand integration branch patterns (default: ['dev/goal/*'])."""
    raw = cfg.get("integration_branch_patterns")
    patterns: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            pat = str(item or "").strip()
            if pat and pat not in patterns:
                patterns.append(pat)
    if not patterns:
        patterns.append("dev/goal/*")
    return patterns


def extract_goal_id_from_branch(branch: str, patterns: list[str] | None = None) -> str | None:
    """Extract a single valid Goal ID segment from an on-demand branch name matching `patterns`."""
    br = str(branch or "").strip()
    if not br:
        return None
    for pat in (patterns or ["dev/goal/*"]):
        if pat.endswith("/*"):
            prefix = pat[:-1]  # keeps trailing '/'
            if br.startswith(prefix):
                seg = br[len(prefix):]
                if "/" not in seg and ".." not in seg and GOAL_BRANCH_SEGMENT_RE.fullmatch(seg):
                    return seg
    return None


def match_integration_branch(branch: str | None, cfg: dict[str, Any]) -> tuple[bool, str | None]:
    """Return (matched, goal_id_or_none) for exact allowed branches or single-segment patterns."""
    br = str(branch or "").strip()
    if not br:
        return False, None
    patterns = get_integration_branch_patterns(cfg)
    gid = extract_goal_id_from_branch(br, patterns)
    if gid:
        return True, gid
    allowed = get_allowed_integration_branches(cfg)
    if br in allowed:
        return True, None
    return False, None


def get_local_integration_branch_override(repo_root: Path, *, env_branch: str = "") -> tuple[str, str]:
    """Return (branch, source) for non-tracked local workline binding.

    Priority order:
      1. Caller-supplied env_branch (FORGE_INTEGRATION_BRANCH)
      2. Repo-local git config `forge.integrationBranch`
      3. Empty string (fall back to shared config)
    """
    env_val = str(env_branch or "").strip()
    if env_val:
        return env_val, "env:FORGE_INTEGRATION_BRANCH"
    try:
        proc = subprocess.run(
            ["git", "config", "--local", "--get", "forge.integrationBranch"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0:
            val = proc.stdout.strip()
            if val:
                return val, "git_config:forge.integrationBranch"
    except OSError:
        pass
    return "", ""


def resolve_effective_integration_branch(
    repo_root: Path,
    cfg: dict[str, Any] | None = None,
    *,
    explicit_branch: str = "",
    env_branch: str = "",
) -> str:
    """Resolve the concrete active integration branch for `repo_root`.

    Priority:
      1. Caller-supplied `explicit_branch`
      2. Current checked-out Git branch if it matches `integration_branch_patterns` (e.g. `dev/goal/<id>`)
      3. Non-tracked local override (`FORGE_INTEGRATION_BRANCH` or `git config --local forge.integrationBranch`)
      4. Current checked-out Git branch if it is in `allowed_integration_branches` (legacy compatibility)
      5. Configured `integration_branch` fallback (default `dev/auto-dev`)
    """
    exp = str(explicit_branch or "").strip()
    if exp:
        return exp
    loaded = cfg if isinstance(cfg, dict) else load_config(repo_root)
    cur_branch = ""
    try:
        proc = subprocess.run(
            ["git", "symbolic-ref", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0:
            cur_branch = proc.stdout.strip()
    except OSError:
        cur_branch = ""
    patterns = get_integration_branch_patterns(loaded)
    if cur_branch and extract_goal_id_from_branch(cur_branch, patterns):
        return cur_branch
    ov_branch, _ov_src = get_local_integration_branch_override(
        repo_root,
        env_branch=env_branch,
    )
    if ov_branch:
        return ov_branch
    allowed = get_allowed_integration_branches(loaded)
    if cur_branch and cur_branch in allowed:
        return cur_branch
    return str(loaded.get("integration_branch") or "dev/auto-dev").strip()


def _load_schema_compat_module():
    """Load sibling schema_compat.py whether imported as a package or standalone module."""
    if __package__:
        from . import schema_compat as _sc
        return _sc
    import importlib.util as _ilu
    sc_path = Path(__file__).resolve().with_name("schema_compat.py")
    if not sc_path.is_file():
        return None
    spec = _ilu.spec_from_file_location("_forge_lib_schema_compat", sc_path)
    if spec is None or spec.loader is None:
        return None
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_config(repo_root: Path) -> dict[str, Any]:
    """Load `.agents/config.json` merged with safe `DEFAULT_CONFIG` defaults and lazy schema normalization."""
    cfg_path = repo_root / ".agents/config.json"
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    if cfg_path.is_file():
        user_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        for k, v in user_cfg.items():
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k].update(v)
            else:
                merged[k] = v
    sc_mod = _load_schema_compat_module()
    if sc_mod is not None:
        merged = sc_mod.normalize_config(merged)
    merged["integration_branches"] = get_allowed_integration_branches(merged)
    return merged


def is_session_continuation_enabled(repo_root: Path, *, cfg: dict[str, Any] | None = None) -> bool:
    """Return True only when experimental native CLI session continuation is explicitly enabled.

    Unverified native CLI resume remains experimental and disabled by default to avoid
    untested flag incompatibilities across codex/claude/opencode/dsh versions.
    """
    loaded_cfg = cfg if isinstance(cfg, dict) else load_config(repo_root)
    sc_cfg = loaded_cfg.get("session_continuation")
    if isinstance(sc_cfg, dict) and sc_cfg.get("enabled") is True:
        return True
    proto_cfg = loaded_cfg.get("protocol")
    if isinstance(proto_cfg, dict) and proto_cfg.get("experimental_session_continuation") is True:
        return True
    return False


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
        "github_enabled": False,
        "github_repo": "",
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
    merged_sources["github_enabled"] = bool(merged_sources.get("github_enabled", False))
    merged_sources["github_repo"] = str(merged_sources.get("github_repo") or "").strip()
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
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def resolve_program_runtime(
    repo_root: Path,
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    py_cmd: str = "python3",
    is_win: bool = False,
) -> dict[str, Any]:
    """Resolve the genuinely available Forge program location for Vendored vs Thin-Repo hosts.

    Never fakes readiness: returns ``available=False`` unless either vendored `.agents/scripts/`
    files exist in ``repo_root`` OR a runnable packaged `forge` CLI / `agateon_forge` module
    is genuinely present in the active environment.
    """
    import importlib.util as _ilu

    proto_rel = ".agents/scripts/proto.py"
    loop_py_rel = ".agents/scripts/forge-loop.py"
    loop_sh_rel = ".agents/scripts/forge-loop.sh"

    vendored_proto = (repo_root / proto_rel).is_file()
    vendored_loop_py = (repo_root / loop_py_rel).is_file()
    vendored_loop_sh = (repo_root / loop_sh_rel).is_file()
    posix_sh = (which_fn("sh") is not None) or (which_fn("bash") is not None)

    if vendored_proto:
        if is_win:
            use_py_loop = vendored_loop_py
            loop_ok = bool(vendored_loop_py or (vendored_loop_sh and posix_sh))
        else:
            use_py_loop = bool(vendored_loop_py and not vendored_loop_sh)
            loop_ok = bool(vendored_loop_py or vendored_loop_sh)
        loop_rel = loop_py_rel if use_py_loop else loop_sh_rel
        loop_cmd = f"{py_cmd} {loop_py_rel}" if use_py_loop else f"sh {loop_sh_rel}"
        return {
            "program_mode": "vendored",
            "proto_available": True,
            "proto_cmd": f"{py_cmd} {proto_rel}",
            "connector_cmd": f"{py_cmd} .agents/scripts/connector_turn.py",
            "loop_available": loop_ok,
            "loop_rel": loop_rel,
            "loop_cmd": loop_cmd,
            "vendored_loop_sh": vendored_loop_sh,
            "posix_shell_available": posix_sh,
        }

    # Thin-Repo: check genuine packaged CLI on PATH first
    forge_bin = which_fn("forge")
    if forge_bin is not None:
        return {
            "program_mode": "thin_cli",
            "proto_available": True,
            "proto_cmd": "forge proto",
            "connector_cmd": "forge connector",
            "loop_available": True,
            "loop_rel": "forge loop",
            "loop_cmd": "forge loop",
            "vendored_loop_sh": False,
            "posix_shell_available": posix_sh,
        }

    # Thin-Repo fallback: check if `agateon_forge` package is genuinely importable & has bundled scripts
    scripts_dir = Path(__file__).resolve().parents[1]
    bundled_proto = (scripts_dir / "proto.py").is_file()
    bundled_loop = (scripts_dir / "forge-loop.py").is_file()
    pkg_spec = None
    try:
        pkg_spec = _ilu.find_spec("agateon_forge")
    except (ImportError, ValueError):
        pkg_spec = None
    if pkg_spec is not None and bundled_proto:
        return {
            "program_mode": "thin_module",
            "proto_available": True,
            "proto_cmd": f"{py_cmd} -m agateon_forge proto",
            "connector_cmd": f"{py_cmd} -m agateon_forge connector",
            "loop_available": bundled_loop,
            "loop_rel": f"{py_cmd} -m agateon_forge loop",
            "loop_cmd": f"{py_cmd} -m agateon_forge loop",
            "vendored_loop_sh": False,
            "posix_shell_available": posix_sh,
        }

    return {
        "program_mode": "missing",
        "proto_available": False,
        "proto_cmd": "",
        "connector_cmd": "",
        "loop_available": False,
        "loop_rel": loop_py_rel,
        "loop_cmd": "",
        "vendored_loop_sh": vendored_loop_sh,
        "posix_shell_available": posix_sh,
    }


def resolve_runtime_command(
    repo_root: Path | str,
    kind: str,
    py_cmd: str = "python3",
    *,
    which_fn: Callable[[str], str | None] | None = None,
    is_win: bool | None = None,
) -> str:
    """Resolve a runnable Forge runtime command without hardcoding Thin-Repo legacy paths.

    Vendored hosts (with ``.agents/scripts/`` present) keep using their local scripts;
    Thin-Repo hosts resolve to the packaged ``forge`` CLI / ``agateon_forge`` module.
    """
    root = Path(repo_root)
    resolver = shutil.which if which_fn is None else which_fn
    kind_norm = str(kind or "").strip().lower()
    if kind_norm == "loop":
        py_rel = ".agents/scripts/forge-loop.py"
        sh_rel = ".agents/scripts/forge-loop.sh"
        has_py = (root / py_rel).is_file()
        has_sh = (root / sh_rel).is_file()
        posix_sh = (resolver("sh") is not None) or (resolver("bash") is not None)
        eff_win = (os.name == "nt") if is_win is None else bool(is_win)
        if has_py and (eff_win or not posix_sh or not has_sh):
            return f"{py_cmd} {py_rel}"
        if has_sh and (not eff_win or posix_sh):
            return f"sh {sh_rel}"
        if has_py:
            return f"{py_cmd} {py_rel}"
        if resolver("forge") is not None:
            return "forge loop"
        return f"{py_cmd} -m agateon_forge loop"

    vendored = {
        "proto": (".agents/scripts/proto.py", "proto"),
        "hygiene": (".agents/scripts/hygiene_check.py", "hygiene"),
        "connector": (".agents/scripts/connector_turn.py", "connector"),
    }
    entry = vendored.get(kind_norm)
    if entry is None:
        raise ValueError(f"Unknown Forge runtime command kind: {kind!r}")
    rel, subcommand = entry
    if (root / rel).is_file():
        return f"{py_cmd} {rel}"
    if resolver("forge") is not None:
        return f"forge {subcommand}"
    return f"{py_cmd} -m agateon_forge {subcommand}"


def probe_capabilities(
    repo_root: Path,
    *,
    which_fn: Callable[[str], str | None] = shutil.which,
    check_remote: bool = True,
    run_cmd_fn: Callable[..., subprocess.CompletedProcess[str] | None] | None = None,
    custom_harness_cmd: str | None = None,
    is_windows: bool | None = None,
    verify_harness: bool = False,
) -> dict[str, Any]:
    """Probe local host trigger & execution capabilities honestly (never inspects env tokens/secrets).

    Maps detected capabilities to Forge v0.4.0 §3.3 4-tier trigger model:
      - tier_1: program_event_driven (verified event workflow + forge-loop + gh CLI + CLI harness + git)
      - tier_2: program_scheduled (cron/systemd + forge-loop + CLI harness + git)
      - tier_3: agent_scheduled (program scheduler/workflow available without local CLI harness)
      - tier_4: interactive (no verified background programmatic trigger)
    """
    runner = run_cmd_fn or _run_readonly
    eff_win = (os.name == "nt") if is_windows is None else bool(is_windows)
    policy = load_project_policy(repo_root)
    input_sources = policy.get("input_sources") or {}

    git_bin = which_fn("git") is not None
    in_repo = False
    has_origin = False
    if git_bin:
        res_in = runner(["git", "rev-parse", "--is-inside-work-tree"], repo_root)
        in_repo = bool(res_in and res_in.returncode == 0 and res_in.stdout.strip() == "true")
        if in_repo:
            res_orig = runner(["git", "remote", "get-url", "origin"], repo_root)
            has_origin = bool(res_orig and res_orig.returncode == 0 and res_orig.stdout.strip())

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 11)
    gh_available = which_fn("gh") is not None
    prog_rt = resolve_program_runtime(
        repo_root,
        which_fn=which_fn,
        py_cmd="python" if eff_win else "python3",
        is_win=eff_win,
    )
    forge_loop_py_available = bool((repo_root / ".agents/scripts/forge-loop.py").is_file() or (prog_rt["program_mode"] in {"thin_cli", "thin_module"} and prog_rt["loop_available"]))
    forge_loop_sh_available = bool(prog_rt["vendored_loop_sh"])
    posix_shell_available = bool(prog_rt["posix_shell_available"])
    forge_loop_available = bool(prog_rt["loop_available"])
    forge_loop_rel = str(prog_rt["loop_rel"])
    crontab_available = which_fn("crontab") is not None
    systemctl_available = which_fn("systemctl") is not None

    wf_dir = repo_root / ".github/workflows"
    wf_files = sorted(list(wf_dir.glob("*.yml")) + list(wf_dir.glob("*.yaml"))) if wf_dir.is_dir() else []
    event_trigger_configured = False
    scheduled_workflow_configured = False
    for wf in wf_files:
        try:
            txt = wf.read_text(encoding="utf-8")
            if ("issues:" in txt or "pull_request_review:" in txt) and ("proto.py" in txt or "forge proto" in txt or "protocol-gate.yml" in txt):
                event_trigger_configured = True
            if "schedule:" in txt and ("cron:" in txt or "proto.py" in txt or "forge-loop" in txt or "forge loop" in txt or "forge proto" in txt):
                scheduled_workflow_configured = True
        except OSError:
            continue

    ci_placeholder_detected = False
    project_ci_configured = False
    for wf in wf_files:
        try:
            if wf.name in {"ci.yml", "ci.yaml", "ci-thin.yml", "ci-thin.yaml"}:
                txt = wf.read_text(encoding="utf-8")
                if "Configure your real project build/test command" in txt or ("project-tests" in txt and "exit 1" in txt):
                    ci_placeholder_detected = True
                else:
                    project_ci_configured = True
        except OSError:
            continue
    forge_protocol_ready = bool(git_bin and in_repo and py_ok and prog_rt["proto_available"])

    try:
        from . import loop_helpers as _lh
    except ImportError:
        _lh = None  # type: ignore[assignment]

    def _has_bin(name: str) -> bool:
        if _lh is not None:
            return _lh.discover_harness_binary(name, which_fn=which_fn) is not None
        return which_fn(name) is not None

    cli_harnesses = [name for name in ("codex", "claude", "opencode") if _has_bin(name)]
    custom_cmd_configured = bool((custom_harness_cmd or "").strip())
    has_cli_harness = bool(cli_harnesses or custom_cmd_configured)
    has_scheduler = crontab_available or systemctl_available

    missing: list[str] = []
    if not git_bin:
        missing.append("git")
    elif not in_repo:
        missing.append("git_worktree")
    if not py_ok:
        missing.append("python>=3.11")
    if not forge_loop_available:
        if forge_loop_sh_available and eff_win and not posix_shell_available:
            missing.append("posix_shell(sh|bash)")
        else:
            missing.append("forge-loop.py|forge-loop.sh")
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
        loop_name = Path(forge_loop_rel).name
        degradation = f"No verified Tier 1 event-trigger workflow; using Tier 2 program-scheduled trigger (cron/systemd + {loop_name}) with zero idle model cost."
    elif git_bin and in_repo and py_ok and forge_loop_available and (has_scheduler or scheduled_workflow_configured):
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
    gh_auth_ok = False
    if not gh_available:
        gh_probe: dict[str, Any] = {"status": "BLOCKED", "blocker_reason": "gh CLI binary not found in PATH."}
    elif check_remote:
        gh_auth = runner(["gh", "auth", "status"], repo_root, timeout=5.0)
        if gh_auth is not None and gh_auth.returncode == 0:
            gh_auth_ok = True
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
        ls_res = runner(["git", "ls-remote", "--exit-code", "origin", "HEAD"], repo_root, timeout=5.0)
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

    # 3-layer capability matrix: component_present vs configured vs actually_usable
    github_configured = bool(
        input_sources.get("github_enabled", False)
        or input_sources.get("github_repo")
        or input_sources.get("writeback_sink") == "github"
    )
    github_usable = bool(gh_available and check_remote and gh_auth_ok)
    if not gh_available:
        gh_matrix_status = "BLOCKED"
        gh_matrix_detail = "gh CLI binary not found in PATH."
    elif github_usable and github_configured:
        gh_matrix_status = "AVAILABLE"
        gh_matrix_detail = "gh CLI installed, authenticated, and configured in .agents/config.json."
    elif github_usable:
        gh_matrix_status = "UNCONFIGURED"
        gh_matrix_detail = "gh CLI installed and authenticated, but GitHub input/writeback is not configured in .agents/config.json."
    elif not check_remote:
        gh_matrix_status = "UNVERIFIED"
        gh_matrix_detail = "gh CLI installed (remote auth check skipped via --no-remote)."
    else:
        gh_matrix_status = "BLOCKED"
        gh_matrix_detail = (
            "gh CLI installed and configured in .agents/config.json, but not authenticated (gh auth status failed)."
            if github_configured
            else "gh CLI installed, but neither configured in .agents/config.json nor authenticated (gh auth status failed)."
        )

    local_cron_configured = False
    if crontab_available:
        cron_res = runner(["crontab", "-l"], repo_root, timeout=3.0)
        if cron_res is not None and cron_res.returncode == 0 and "forge-loop.sh" in (cron_res.stdout or ""):
            local_cron_configured = True
    agents_dir = repo_root / ".agents"
    local_unit_configured = bool(
        agents_dir.is_dir()
        and (list(agents_dir.glob("*.timer")) or list(agents_dir.glob("*.cron")))
    )
    scheduler_configured = bool(event_trigger_configured or local_cron_configured or local_unit_configured)
    scheduler_usable = bool(has_scheduler and scheduler_configured)
    if scheduler_usable:
        sched_matrix_status = "AVAILABLE"
        sched_matrix_detail = "Scheduler binary present and trigger configuration detected."
    elif has_scheduler and not scheduler_configured:
        sched_matrix_status = "UNCONFIGURED"
        sched_matrix_detail = "Scheduler binary present, but no verified event workflow or local cron/systemd unit is configured."
    else:
        sched_matrix_status = "BLOCKED"
        sched_matrix_detail = "Neither crontab nor systemctl binary found in PATH."

    harness_configured = forge_loop_available
    harness_version_checked = False
    harness_live_verified = False
    harness_usable = False
    custom_cmd_exe = ""
    if custom_cmd_configured:
        try:
            parts = shlex.split(custom_harness_cmd or "")
            custom_cmd_exe = parts[0] if parts else ""
        except ValueError:
            custom_cmd_exe = ""
    custom_cmd_path_obj = Path(custom_cmd_exe) if custom_cmd_exe else None
    custom_cmd_on_fs = bool(
        custom_cmd_path_obj is not None
        and custom_cmd_path_obj.is_file()
        and (eff_win or os.access(custom_cmd_path_obj, os.X_OK))
    )
    custom_cmd_present = bool(
        custom_cmd_exe and (which_fn(custom_cmd_exe) is not None or custom_cmd_on_fs)
    )
    selected_harness = ""
    if custom_cmd_configured:
        selected_harness = "custom"
    elif cli_harnesses:
        selected_harness = cli_harnesses[0]
    harness_component_present = custom_cmd_present if selected_harness == "custom" else bool(cli_harnesses)
    harness_names_label = (
        "custom"
        if selected_harness == "custom"
        else (", ".join(cli_harnesses) if cli_harnesses else "none")
    )
    if selected_harness == "custom":
        if not custom_cmd_present:
            harness_component_present = False
            harness_version_checked = False
            harness_live_verified = False
            harness_usable = False
            harness_matrix_status = "BLOCKED"
            harness_matrix_detail = (
                f"Custom harness executable ({custom_cmd_exe or custom_harness_cmd!r}) not found or not executable."
            )
        elif not harness_configured:
            harness_matrix_status = "UNCONFIGURED"
            harness_matrix_detail = f"Custom harness executable ({custom_cmd_exe}) found, but {forge_loop_rel} is missing."
        else:
            harness_component_present = True
            harness_version_checked = False
            harness_live_verified = False
            harness_usable = False
            harness_matrix_status = "UNVERIFIED"
            harness_matrix_detail = (
                f"Custom harness executable ({custom_cmd_exe}) found and {forge_loop_rel} installed, "
                "but command has not been executed or live-verified."
            )
    elif selected_harness and harness_configured:
        if verify_harness:
            probe_target = selected_harness
            v_res = runner([probe_target, "--version"], repo_root, timeout=5.0)
            if v_res is not None and v_res.returncode == 0:
                harness_version_checked = True
                harness_live_verified = False
                harness_usable = False
                harness_matrix_status = "VERSION_ONLY"
                harness_matrix_detail = (
                    f"CLI harness ({probe_target}) version check passed (`{probe_target} --version`), "
                    f"and {forge_loop_rel} installed; live launch/auth not yet verified."
                )
            else:
                harness_version_checked = False
                harness_live_verified = False
                harness_usable = False
                harness_matrix_status = "BLOCKED"
                harness_matrix_detail = (
                    f"CLI harness ({probe_target}) binary present, but version check (`{probe_target} --version`) failed."
                )
        else:
            harness_matrix_status = "UNVERIFIED"
            harness_matrix_detail = (
                f"CLI harness ({harness_names_label}) binary present and {forge_loop_rel} installed, "
                "but live launch/auth is unverified (re-run with --verify-harness to check)."
            )
    elif cli_harnesses and not harness_configured:
        harness_matrix_status = "UNCONFIGURED"
        harness_matrix_detail = f"CLI harness ({harness_names_label}) present, but {forge_loop_rel} is missing."
    else:
        harness_matrix_status = "BLOCKED"
        harness_matrix_detail = "No local CLI harness (codex, claude, opencode) found in PATH."

    harness_not_blocked = harness_component_present and harness_matrix_status != "BLOCKED"
    if (
        git_bin
        and in_repo
        and py_ok
        and forge_loop_available
        and gh_available
        and github_configured
        and github_usable
        and harness_not_blocked
        and event_trigger_configured
    ):
        current_runnable_tier = "tier_1"
    elif git_bin and in_repo and py_ok and forge_loop_available and harness_not_blocked and scheduler_usable:
        current_runnable_tier = "tier_2"
    elif git_bin and in_repo and py_ok and forge_loop_available and (scheduler_usable or scheduled_workflow_configured):
        current_runnable_tier = "tier_3"
    else:
        current_runnable_tier = "tier_4"

    capability_matrix = {
        "github": {
            "component_present": gh_available,
            "configured": github_configured,
            "actually_usable": github_usable,
            "status": gh_matrix_status,
            "detail": gh_matrix_detail,
        },
        "scheduler": {
            "component_present": has_scheduler,
            "configured": scheduler_configured,
            "actually_usable": scheduler_usable,
            "status": sched_matrix_status,
            "detail": sched_matrix_detail,
        },
        "harness": {
            "component_present": harness_component_present,
            "version_checked": harness_version_checked,
            "configured": harness_configured,
            "live_verified": harness_live_verified,
            "actually_usable": harness_usable,
            "status": harness_matrix_status,
            "detail": harness_matrix_detail,
        },
    }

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

    # Orthogonal 4-axis runtime resolution (control_plane / trigger / transport / adapter)
    default_adapter_cfg = str((load_config(repo_root).get("protocol") or {}).get("default_adapter") or "").strip()
    if default_adapter_cfg == "connector-3d" or (not git_bin) or (in_repo and not has_origin and not forge_protocol_ready):
        resolved_transport = "connector_3d" if default_adapter_cfg == "connector-3d" else "native_git"
    else:
        resolved_transport = "native_git"

    if eff_win:
        exe = str(sys.executable or "").strip()
        if exe and "windowsapps" not in exe.lower():
            raw_py = exe
        else:
            raw_py = next(
                (
                    cand
                    for name in ("python", "python3", "py")
                    for cand in [which_fn(name)]
                    if cand and "windowsapps" not in cand.lower()
                ),
                exe or "python",
            )
        py_cmd = (
            raw_py
            if (raw_py.startswith('"') and raw_py.endswith('"') and len(raw_py) >= 2)
            else (f'"{raw_py}"' if any(ch.isspace() for ch in raw_py) else raw_py)
        )
    else:
        py_cmd = "python3"
    resolution_degradations: list[str] = []
    _eff_proto_cmd = prog_rt["proto_cmd"] or resolve_runtime_command(repo_root, "proto", py_cmd, which_fn=which_fn, is_win=eff_win)
    _eff_loop_cmd = prog_rt["loop_cmd"] or resolve_runtime_command(repo_root, "loop", py_cmd, which_fn=which_fn, is_win=eff_win)
    _eff_conn_cmd = prog_rt["connector_cmd"] or resolve_runtime_command(repo_root, "connector", py_cmd, which_fn=which_fn, is_win=eff_win)
    if resolved_transport == "connector_3d":
        resolved_control_plane = "connector_ci"
        resolved_adapter = "connector-3d"
        resolved_driver_cmd = f"{_eff_conn_cmd} propose --help"
        resolution_degradations.append("Configured for connector-3d transport; use trusted transaction CI path.")
    elif git_bin and in_repo and py_ok and forge_loop_available and has_cli_harness:
        resolved_control_plane = "external_loop"
        if default_adapter_cfg in {"local-cli", "dsh", "gemini-task-sandbox"}:
            resolved_adapter = default_adapter_cfg
        elif which_fn("dsh") is not None and not cli_harnesses and custom_cmd_configured:
            resolved_adapter = "dsh"
        else:
            resolved_adapter = "local-cli"
        if prog_rt["program_mode"] == "vendored" and _eff_loop_cmd.endswith(".py"):
            resolved_driver_cmd = f"{py_cmd} .agents/scripts/forge-loop.py --driver-managed --harness {selected_harness}"
        else:
            resolved_driver_cmd = f"{_eff_loop_cmd} --driver-managed --harness {selected_harness}"
    elif git_bin and in_repo and py_ok and forge_protocol_ready:
        resolved_control_plane = "host_driver"
        if default_adapter_cfg in {"local-cli", "dsh", "gemini-task-sandbox"}:
            resolved_adapter = default_adapter_cfg
        elif which_fn("dsh") is not None:
            resolved_adapter = "dsh"
        else:
            resolved_adapter = "gemini-task-sandbox"
        resolved_driver_cmd = f"{_eff_proto_cmd} driver-begin --host-driver --owner <WORKER_ID> --json"
        if not has_cli_harness:
            resolution_degradations.append("No native CLI harness (codex/claude/opencode) or FORGE_HARNESS_CMD detected; using host_driver control plane (main session acts as lightweight Driver and delegates REVIEW/T001/T998/T999 to fresh independent SubAgents).")
        if not forge_loop_available:
            if forge_loop_sh_available and eff_win and not posix_shell_available:
                resolution_degradations.append("Only .agents/scripts/forge-loop.sh is present, but no POSIX shell (sh/bash) was found; using host-session driver-begin/driver-settle control plane.")
            else:
                resolution_degradations.append("Missing vendored or packaged forge-loop entrypoint; using host-session driver-begin/driver-settle control plane.")
    else:
        resolved_control_plane = "interactive_fallback"
        resolved_adapter = default_adapter_cfg or "local-cli"
        resolved_driver_cmd = f"{_eff_proto_cmd} check" if _eff_proto_cmd else "forge proto check"
        resolution_degradations.append("Missing core Forge runtime prerequisites (git/python>=3.11 and vendored scripts or packaged forge CLI); cannot start automated driver.")

    if tier == "tier_1":
        resolved_trigger = "event_driven"
    elif tier == "tier_2" and (local_cron_configured or local_unit_configured):
        resolved_trigger = "program_scheduled"
    elif tier == "tier_3" and (local_cron_configured or local_unit_configured or scheduled_workflow_configured):
        resolved_trigger = "agent_scheduled"
    else:
        resolved_trigger = "on_demand"
        if tier in {"tier_2", "tier_3"} and not (local_cron_configured or local_unit_configured or scheduled_workflow_configured):
            resolution_degradations.append("Scheduler binary present but no Forge cron/systemd/schedule workflow is configured; trigger remains on_demand.")

    runtime_resolution = {
        "control_plane": resolved_control_plane,
        "trigger": resolved_trigger,
        "transport": resolved_transport,
        "adapter": resolved_adapter,
        "selected_harness": selected_harness,
        "driver_command": resolved_driver_cmd,
        "degradation_reasons": resolution_degradations,
    }

    return {
        "highest_supported_tier": tier,
        "current_runnable_tier": current_runnable_tier,
        "tier_label": label,
        "zero_idle_model_cost": zero_idle,
        "forge_protocol_ready": forge_protocol_ready,
        "project_ci_configured": project_ci_configured,
        "ci_placeholder_detected": ci_placeholder_detected,
        "capabilities": {
            "git": {"available": git_bin, "in_repo": in_repo, "has_origin": has_origin},
            "python": {"version": py_ver, "meets_minimum": py_ok},
            "gh_cli": {"available": gh_available},
            "forge_loop": {
                "available": forge_loop_available,
                "path": forge_loop_rel,
                "py_available": forge_loop_py_available,
                "sh_available": forge_loop_sh_available,
                "posix_shell_available": posix_shell_available,
            },
            "crontab": {"available": crontab_available},
            "systemctl": {"available": systemctl_available},
            "github_workflows": {
                "available": bool(wf_files),
                "event_trigger_configured": event_trigger_configured,
                "project_ci_configured": project_ci_configured,
                "ci_placeholder_detected": ci_placeholder_detected,
            },
            "cli_harnesses": {
                "available": cli_harnesses,
                "any": has_cli_harness,
                "native_cli_harnesses": cli_harnesses,
                "custom_harness_cmd_configured": bool((custom_harness_cmd or "").strip()),
                "session_continuation": {
                    "codex": {
                        "mode": "native_cli_resume",
                        "experimental": True,
                        "enabled": is_session_continuation_enabled(repo_root),
                        "capture_flag": "--json",
                        "resume_subcommand": "exec resume <session_id>",
                        "binary_present": which_fn("codex") is not None,
                        "live_binary_verified": False,
                    },
                    "claude": {
                        "mode": "native_cli_resume",
                        "experimental": True,
                        "enabled": is_session_continuation_enabled(repo_root),
                        "capture_flag": "--output-format json",
                        "resume_flag": "--resume <session_id>",
                        "binary_present": which_fn("claude") is not None,
                        "live_binary_verified": False,
                    },
                    "opencode": {
                        "mode": "native_cli_resume",
                        "experimental": True,
                        "enabled": is_session_continuation_enabled(repo_root),
                        "capture_flag": "--format json",
                        "resume_flag": "--session <session_id>",
                        "binary_present": _has_bin("opencode"),
                        "live_binary_verified": False,
                    },
                    "dsh": {
                        "mode": "platform_or_custom_cmd_only",
                        "experimental": True,
                        "enabled": is_session_continuation_enabled(repo_root),
                        "native_cli_resume": False,
                        "live_binary_verified": False,
                        "note": "No standardized headless DSH CLI resume contract; use DSH platform-native continuation or FORGE_HARNESS_CMD with FORGE_NATIVE_SESSION_ID.",
                    },
                },
                "external_native_automation": {
                    "dsh": {
                        "binary_present": _has_bin("dsh"),
                        "custom_cmd_configured": bool((custom_harness_cmd or "").strip()),
                        "available": bool((custom_harness_cmd or "").strip()),
                        "note": "DSH CLI flags vary by version; use DSH native automation or set FORGE_HARNESS_CMD.",
                    }
                },
            },
        },
        "capability_matrix": capability_matrix,
        "runtime_resolution": runtime_resolution,
        "missing_capabilities": missing,
        "degradation_reason": degradation,
        "section_5_6_probe": section_5_6_probe,
    }



WRITEBACK_MARKER_RE = re.compile(r"<!--\s*forge-writeback-id:\s*([^\s>]+)\s*-->")
LINK_NEXT_RE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')


def parse_link_next(link_header: str) -> str | None:
    """Extract relative API endpoint for rel="next" from an HTTP Link header."""
    if not link_header:
        return None
    m = LINK_NEXT_RE.search(link_header)
    if not m:
        return None
    url = m.group(1).strip()
    prefix = "https://api.github.com/"
    if url.startswith(prefix):
        return url[len(prefix):]
    return url.lstrip("/")


def _extract_label_names(raw_labels: Any) -> list[str]:
    if not isinstance(raw_labels, list):
        return []
    names: list[str] = []
    for lbl in raw_labels:
        if isinstance(lbl, dict):
            name = str(lbl.get("name") or "").strip()
        else:
            name = str(lbl or "").strip()
        if name:
            names.append(name)
    return sorted(set(names))


def compute_semantic_revision(source_type: str, payload: dict[str, Any]) -> str:
    """Compute a deterministic semantic revision hash ignoring raw updated_at noise."""
    user_login = ""
    if isinstance(payload.get("user"), dict):
        user_login = str(payload["user"].get("login") or "").strip()

    if source_type == "github_issue":
        canonical: dict[str, Any] = {
            "type": "github_issue",
            "number": payload.get("number"),
            "title": str(payload.get("title") or "").strip(),
            "body": str(payload.get("body") or "").strip(),
            "state": str(payload.get("state") or "open").strip().lower(),
            "labels": _extract_label_names(payload.get("labels")),
        }
    elif source_type == "github_pr":
        head = payload.get("head") if isinstance(payload.get("head"), dict) else {}
        base = payload.get("base") if isinstance(payload.get("base"), dict) else {}
        canonical = {
            "type": "github_pr",
            "number": payload.get("number"),
            "title": str(payload.get("title") or "").strip(),
            "body": str(payload.get("body") or "").strip(),
            "state": str(payload.get("state") or "open").strip().lower(),
            "draft": bool(payload.get("draft", False)),
            "head_sha": str(head.get("sha") or "").strip(),
            "base_ref": str(base.get("ref") or "").strip(),
            "labels": _extract_label_names(payload.get("labels")),
        }
    elif source_type in {"github_pr_review", "pr_review"}:
        canonical = {
            "type": "github_pr_review",
            "id": payload.get("id"),
            "commit_id": str(payload.get("commit_id") or "").strip(),
            "state": str(payload.get("state") or "").strip().upper(),
            "body": str(payload.get("body") or "").strip(),
            "user": user_login,
        }
    elif source_type == "github_issue_comment":
        canonical = {
            "type": "github_issue_comment",
            "id": payload.get("id"),
            "body": str(payload.get("body") or "").strip(),
            "user": user_login,
        }
    elif source_type == "github_pr_review_comment":
        canonical = {
            "type": "github_pr_review_comment",
            "id": payload.get("id"),
            "commit_id": str(payload.get("commit_id") or "").strip(),
            "path": str(payload.get("path") or "").strip(),
            "line": payload.get("line") if payload.get("line") is not None else payload.get("original_line"),
            "diff_hunk": str(payload.get("diff_hunk") or "").strip(),
            "in_reply_to_id": payload.get("in_reply_to_id"),
            "body": str(payload.get("body") or "").strip(),
            "user": user_login,
        }
    else:
        canonical = {
            "type": source_type,
            "id": payload.get("id") or payload.get("number"),
            "title": str(payload.get("title") or "").strip(),
            "body": str(payload.get("body") or "").strip(),
        }

    import hashlib

    raw = json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def github_writeback_target(source_id: str, source_ref: str = "") -> str:
    """Return the canonical GitHub issue-comments target for an existing source."""
    source = re.fullmatch(
        r"(?P<kind>issue|pr|pr_review):(?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(?P<number>[1-9][0-9]*)(?P<review>:[0-9]+)?",
        source_id,
    )
    if not source or bool(source["review"]) != (source["kind"] == "pr_review"):
        raise ValueError("GitHub writeback source must identify a specific Issue, PR, or PR review.")
    target = f"{source['slug'].lower()}#{source['number']}"
    if source_ref:
        ref = re.fullmatch(
            r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/(issues|pull)/([1-9][0-9]*)(?:#[^\s]+)?",
            source_ref,
            flags=re.IGNORECASE,
        )
        kind = "issues" if source["kind"] == "issue" else "pull"
        if not ref or f"{ref[1].lower()}#{ref[3]}" != target or ref[2].lower() != kind:
            raise ValueError("GitHub writeback source ID and URL point to different targets.")
    return target


def github_publisher_login(user: Any) -> str:
    return str(user.get("login") or "").strip().lower() if isinstance(user, dict) else ""


def trusted_github_publishers(policy: dict[str, Any]) -> set[str]:
    publishers = policy.get("trusted_publishers")
    return {p.lower().strip() for p in publishers if isinstance(p, str) and p.strip()} if isinstance(publishers, list) else set()


def github_comment_matches_intent(
    comment: dict[str, Any], record: dict[str, Any], *, target: str, trusted_publishers: set[str],
) -> bool:
    user = comment.get("user")
    author = github_publisher_login(user)
    comment_id = comment.get("id")
    slug, number = target.rsplit("#", 1)
    issue_url = f"https://api.github.com/repos/{slug}/issues/{number}"
    return (
        bool(author) and author in trusted_publishers and author == record.get("publisher")
        and isinstance(user, dict) and str(user.get("id") or "") == str(record.get("publisher_id") or "")
        and bool(record.get("publisher_id"))
        and isinstance(comment_id, int) and comment_id > 0
        and record.get("writeback_target") == target
        and str(comment.get("issue_url") or "").lower() == issue_url
        and comment.get("body") == record.get("writeback_marked_body")
    )


def is_trusted_own_writeback(
    comment: dict[str, Any], *, pstate: dict[str, Any], target: str, trusted_publishers: set[str],
) -> tuple[bool, str]:
    """Suppress only the verified identity, target and content of a completed writeback."""
    marker = WRITEBACK_MARKER_RE.search(str(comment.get("body") or ""))
    if not marker:
        return False, "no_marker"
    wb_id = marker.group(1).strip()
    for record in pstate.get("pending_writebacks", []):
        if (
            isinstance(record, dict) and record.get("id") == wb_id and record.get("writeback_id") == wb_id
            and record.get("status") == "completed" and record.get("remote_comment_id") == comment.get("id")
            and github_comment_matches_intent(comment, record, target=target, trusted_publishers=trusted_publishers)
        ):
            return True, f"trusted_own_writeback:{wb_id}"
    return False, "unverified_writeback"


def fetch_github_paginated(
    fetch_page_fn: Callable[[str], tuple[Any | None, str | None, list[str]]],
    endpoint: str,
    *,
    max_pages: int = 20,
) -> tuple[list[Any] | None, dict[str, Any], list[str]]:
    """Follow rel="next" pagination across pages with overlap deduplication and safe cursor tracking."""
    cur_endpoint: str | None = endpoint.lstrip("/")
    pages_fetched = 0
    collected: list[Any] = []
    seen_keys: set[str] = set()
    all_errors: list[str] = []
    seen_endpoints: set[str] = set()
    truncated = False
    last_cursor = ""
    any_ok = False

    while cur_endpoint and pages_fetched < max_pages:
        if cur_endpoint in seen_endpoints:
            all_errors.append("GitHub pagination repeated an endpoint.")
            truncated = True
            break
        seen_endpoints.add(cur_endpoint)
        data, next_ep, page_errors = fetch_page_fn(cur_endpoint)
        pages_fetched += 1
        all_errors.extend(page_errors)
        if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
            if not all_errors:
                all_errors.append("GitHub pagination returned a malformed collection.")
            return (collected if any_ok else None), {
                "pages_fetched": pages_fetched, "truncated": True,
                "last_cursor": cur_endpoint, "source_error": True,
            }, all_errors
        any_ok = True
        for item in data:
            dedup_id = item.get("id", item.get("number"))
            if dedup_id is not None:
                key = f"{type(dedup_id).__name__}:{dedup_id}"
                if key in seen_keys:
                    continue
                seen_keys.add(key)
            collected.append(item)
        last_cursor = cur_endpoint
        cur_endpoint = next_ep.lstrip("/") if next_ep else None

    if cur_endpoint and pages_fetched >= max_pages:
        truncated = True

    meta = {
        "pages_fetched": pages_fetched,
        "truncated": truncated,
        "last_cursor": last_cursor,
        "next_endpoint": cur_endpoint or "",
        "source_error": bool(all_errors),
    }
    return collected, meta, all_errors


def advance_github_cursors(repo_root: Path, cursors: dict[str, str]) -> dict[str, Any]:
    """Persist safe resumable GitHub cursors to .agents/project-state.json after durable handling."""
    state = load_project_state(repo_root)
    existing = state.get("github_cursors")
    if not isinstance(existing, dict):
        existing = {}
    existing.update({str(k): str(v) for k, v in cursors.items() if str(k) and str(v)})
    state["github_cursors"] = existing
    save_project_state(repo_root, state)
    return existing


HARNESS_ROUTING_ROLES: tuple[str, ...] = ("implement", "review", "meta_audit")
DEFAULT_FAILOVER_TRIGGERS: tuple[str, ...] = (
    "rate_limit",
    "quota_exhausted",
    "unavailable_binary",
    "repeated_timeout",
)
_META_AUDIT_TASK_IDS = frozenset({"T001", "T998", "T999"})


def _normalize_harness_entry(raw: Any, *, is_primary: bool, role: str) -> dict[str, Any] | None:
    if isinstance(raw, str):
        name = raw.strip().lower()
        if not name:
            return None
        return {"harness": name, "cmd": "", "adapter": "", "is_primary": is_primary, "role": role}
    if isinstance(raw, dict):
        name = str(raw.get("harness") or "").strip().lower()
        cmd = str(raw.get("cmd") or "").strip()
        if not name and cmd:
            name = "custom"
        if not name:
            return None
        entry: dict[str, Any] = {
            "harness": name,
            "cmd": cmd,
            "adapter": str(raw.get("adapter") or "").strip(),
            "is_primary": is_primary,
            "role": role,
        }
        if raw.get("timeout") is not None:
            try:
                t_val = int(raw["timeout"])
                if t_val > 0:
                    entry["timeout"] = t_val
            except (TypeError, ValueError):
                pass
        return entry
    return None


def _normalize_role_queue(raw: Any, role: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for idx, cand in enumerate(raw):
            entry = _normalize_harness_entry(cand, is_primary=(idx == 0), role=role)
            if entry is not None:
                items.append(entry)
    elif isinstance(raw, dict):
        primary_raw = raw.get("primary")
        if primary_raw is not None:
            entry = _normalize_harness_entry(primary_raw, is_primary=True, role=role)
            if entry is not None:
                items.append(entry)
        fb_raw = raw.get("fallbacks") if raw.get("fallbacks") is not None else raw.get("fallback")
        if isinstance(fb_raw, list):
            for cand in fb_raw:
                entry = _normalize_harness_entry(cand, is_primary=(not items), role=role)
                if entry is not None:
                    items.append(entry)
        elif fb_raw is not None:
            entry = _normalize_harness_entry(fb_raw, is_primary=(not items), role=role)
            if entry is not None:
                items.append(entry)
    return items


def load_harness_routing(repo_root: Path, *, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Load optional `harness_routing` config from `.agents/config.json`.

    When absent or empty, returns `enabled: False` to preserve zero-config
    single-harness default behavior.
    """
    loaded_cfg = cfg if isinstance(cfg, dict) else load_config(repo_root)
    raw = loaded_cfg.get("harness_routing")
    default_out: dict[str, Any] = {
        "enabled": False,
        "roles": {},
        "failover_on": list(DEFAULT_FAILOVER_TRIGGERS),
        "max_timeouts_before_failover": 2,
    }
    if not isinstance(raw, dict) or not raw:
        return default_out

    raw_roles = raw.get("roles") if isinstance(raw.get("roles"), dict) else raw
    roles: dict[str, list[dict[str, Any]]] = {}
    for role in HARNESS_ROUTING_ROLES:
        if role in raw_roles:
            q = _normalize_role_queue(raw_roles.get(role), role)
            if q:
                roles[role] = q

    raw_triggers = raw.get("failover_on")
    if isinstance(raw_triggers, list) and raw_triggers:
        failover_on = [str(x).strip().lower() for x in raw_triggers if str(x).strip()]
    else:
        failover_on = list(DEFAULT_FAILOVER_TRIGGERS)

    max_to = 2
    if raw.get("max_timeouts_before_failover") is not None:
        try:
            max_to = max(1, int(raw["max_timeouts_before_failover"]))
        except (TypeError, ValueError):
            max_to = 2

    explicit_enabled = raw.get("enabled")
    enabled = bool(roles) if explicit_enabled is None else (bool(explicit_enabled) and bool(roles))
    return {
        "enabled": enabled,
        "roles": roles,
        "failover_on": failover_on,
        "max_timeouts_before_failover": max_to,
    }


def classify_harness_routing_role(mode: str, task_id: str = "", project_action: str = "") -> str:
    """Map dispatch mode/task/action to a harness_routing role key."""
    tid = str(task_id or "").strip().upper()
    m = str(mode or "").strip().upper()
    pa = str(project_action or "").strip().upper()
    if tid in _META_AUDIT_TASK_IDS or "AUDIT" in m or "META" in m or pa in {"RELEASE_OR_RECOVER"}:
        return "meta_audit"
    if m == "REVIEW":
        return "review"
    return "implement"


def resolve_harness_queue(
    routing: dict[str, Any] | None,
    role: str,
    *,
    default_harness: str,
    default_cmd: str = "",
    default_adapter: str = "",
) -> list[dict[str, Any]]:
    """Return ordered primary+fallback harness candidates for `role`."""
    role_key = str(role or "implement").strip().lower()
    if role_key not in HARNESS_ROUTING_ROLES:
        role_key = "implement"
    if isinstance(routing, dict) and routing.get("enabled"):
        roles = routing.get("roles")
        if isinstance(roles, dict):
            q = roles.get(role_key)
            if isinstance(q, list) and q:
                return [dict(item) for item in q if isinstance(item, dict) and item.get("harness")]
    return [
        {
            "harness": str(default_harness or "codex").strip().lower(),
            "cmd": str(default_cmd or "").strip(),
            "adapter": str(default_adapter or "").strip(),
            "is_primary": True,
            "role": role_key,
        }
    ]

