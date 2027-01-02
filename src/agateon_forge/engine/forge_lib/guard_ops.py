"""Stateless lightweight `forge guard` implementation (Goal V513-C4).

Never creates or mutates `.agents/coordination.json`, `GOAL.md`, or `TASKS.yaml`,
and never forces a `dev/auto-dev` branch switch. Stores guard state strictly under
`.forge-guard/` (and optional CI workflow under `.github/workflows/forge-guard.yml`
only when `init --with-ci` is explicitly passed).

100% Python stdlib-only (zero third-party runtime dependencies).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if __package__:
    from . import cli_schema
else:
    import importlib.util as _importlib_util

    _schema_path = Path(__file__).resolve().with_name("cli_schema.py")
    _schema_spec = _importlib_util.spec_from_file_location("forge_lib_cli_schema", _schema_path)
    if _schema_spec is None or _schema_spec.loader is None:
        raise ImportError(f"Unable to load cli_schema from {_schema_path}")
    cli_schema = _importlib_util.module_from_spec(_schema_spec)
    _schema_spec.loader.exec_module(cli_schema)

GUARD_DIR_NAME = ".forge-guard"
GUARD_CONFIG_REL = f"{GUARD_DIR_NAME}/config.json"
GUARD_RECEIPT_REL = f"{GUARD_DIR_NAME}/receipt.json"
GUARD_CI_REL = ".github/workflows/forge-guard.yml"
GUARD_SCHEMA_VERSION = 1
_GUARD_ACTIONS = ("init", "verify", "check")
_GUARD_OPTIONS_WITH_VALUES = frozenset(
    {
        "--repo-root",
        "--verify-cmd",
        "--cmd",
        "--receipt",
        "--session-id",
        "--actor",
        "--timeout",
        "--override-reason",
        "--review-file",
        "--reviewer-session-id",
    }
)

_CI_WORKFLOW_TEMPLATE = """name: Forge Guard Check

on:
  pull_request:
  push:

jobs:
  guard:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - name: Run stateless Forge Guard check
        run: |
          if [ -f .agents/scripts/proto.py ]; then
            python3 .agents/scripts/proto.py guard check --json
          elif [ -f runtime/scripts/proto.py ]; then
            python3 runtime/scripts/proto.py guard check --json
          elif command -v forge >/dev/null 2>&1; then
            forge guard check --json
          elif python3 -c "import agateon_forge" >/dev/null 2>&1; then
            python3 -m agateon_forge guard check --json
          else
            python3 -m pip install --quiet "git+https://github.com/agateon/forge.git"
            python3 -m agateon_forge guard check --json
          fi
"""


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    # contract: V518-C1
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    return _sha256_bytes(norm.encode("utf-8", errors="replace"))


def _run_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def get_git_candidate(repo_root: Path) -> dict[str, Any]:
    """Read current Git HEAD SHA and branch without mutating repo or switching branches."""
    head_res = _run_git(repo_root, "rev-parse", "HEAD")
    branch_res = _run_git(repo_root, "rev-parse", "--abbrev-ref", "HEAD")
    return {
        "is_git": head_res.returncode == 0,
        "candidate_sha": head_res.stdout.strip() if head_res.returncode == 0 else "",
        "branch": branch_res.stdout.strip() if branch_res.returncode == 0 else "",
    }


def _is_guard_internal_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm == GUARD_DIR_NAME or norm.startswith(f"{GUARD_DIR_NAME}/")


def compute_tree_digest(repo_root: Path) -> str:
    """Compute a deterministic fingerprint of working-tree state excluding `.forge-guard/`."""
    from . import coordination_digest

    h = hashlib.sha256()
    cand = get_git_candidate(repo_root)
    if cand["is_git"]:
        h.update(f"head:{cand['candidate_sha']}\n".encode("utf-8"))
        st_res = _run_git(repo_root, "status", "--porcelain=v1", "-z")
        entries = st_res.stdout.split("\0") if st_res.returncode == 0 else []
        relevant: list[str] = []
        i = 0
        while i < len(entries):
            entry = entries[i]
            i += 1
            if not entry:
                continue
            status = entry[:2]
            path = entry[3:]
            if status.startswith("R") or status.startswith("C"):
                # In -z mode, rename/copy carries an extra path entry.
                if i < len(entries):
                    old_path = entries[i]
                    i += 1
                    if _is_guard_internal_path(path) and _is_guard_internal_path(old_path):
                        continue
                    relevant.append(f"{status}:{old_path}->{path}")
                    continue
            if _is_guard_internal_path(path):
                continue
            relevant.append(f"{status}:{path}")

        for item in sorted(relevant):
            h.update(f"status:{item}\n".encode("utf-8"))
            _, path_part = item.split(":", 1)
            if "->" in path_part:
                path_part = path_part.split("->", 1)[1]
            fp = repo_root / path_part
            if fp.is_file():
                try:
                    raw = coordination_digest.normalize_lf_bytes(fp.read_bytes(), path=fp)
                    h.update(f"file:{path_part}:{_sha256_bytes(raw)}\n".encode("utf-8"))
                except OSError:
                    h.update(f"file:{path_part}:UNREADABLE\n".encode("utf-8"))
            else:
                h.update(f"file:{path_part}:MISSING\n".encode("utf-8"))
        return h.hexdigest()

    # Non-Git fallback: hash regular files excluding .forge-guard/ and .git/
    for fp in sorted(repo_root.rglob("*")):
        if not fp.is_file():
            continue
        rel = fp.relative_to(repo_root).as_posix()
        if _is_guard_internal_path(rel) or rel.startswith(".git/"):
            continue
        try:
            raw = coordination_digest.normalize_lf_bytes(fp.read_bytes(), path=fp)
            h.update(f"file:{rel}:{_sha256_bytes(raw)}\n".encode("utf-8"))
        except OSError:
            h.update(f"file:{rel}:UNREADABLE\n".encode("utf-8"))
    return h.hexdigest()


def _resolve_path(repo_root: Path, raw: str | None, default_rel: str) -> Path:
    p = Path(raw) if raw else Path(default_rel)
    return p if p.is_absolute() else (repo_root / p)


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _load_json_object(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, f"File not found: {path}"
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"Invalid JSON in {path}: {exc}"
    if not isinstance(data, dict):
        return None, f"Expected JSON object in {path}"
    return data, None


def _load_guard_config_strict(repo_root: Path) -> tuple[dict[str, Any], str | None]:
    cfg_path = repo_root / GUARD_CONFIG_REL
    if not cfg_path.is_file():
        return {}, None
    data, err = _load_json_object(cfg_path)
    if err is not None or data is None:
        return {}, err or f"Invalid JSON in {cfg_path}"
    return data, None


def _load_guard_config(repo_root: Path) -> dict[str, Any]:
    data, _err = _load_guard_config_strict(repo_root)
    return data


def init_guard(
    repo_root: Path,
    *,
    with_ci: bool = False,
    verify_cmd: str = "",
    require_independent_review: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Initialize lightweight `.forge-guard/config.json` without touching `.agents/`."""
    repo_root = Path(repo_root).resolve()
    config_path = repo_root / GUARD_CONFIG_REL
    created_files: list[str] = []
    skipped_files: list[str] = []

    if config_path.exists() and not force:
        skipped_files.append(GUARD_CONFIG_REL)
    else:
        cfg = {
            "schema_version": GUARD_SCHEMA_VERSION,
            "mode": "guard",
            "default_verify_cmd": verify_cmd,
            "require_independent_review": bool(require_independent_review),
            "created_at": _utc_now_iso(),
        }
        _write_json_atomic(config_path, cfg)
        created_files.append(GUARD_CONFIG_REL)

    if with_ci:
        ci_path = repo_root / GUARD_CI_REL
        if ci_path.exists() and not force:
            skipped_files.append(GUARD_CI_REL)
        else:
            ci_path.parent.mkdir(parents=True, exist_ok=True)
            ci_path.write_text(_CI_WORKFLOW_TEMPLATE, encoding="utf-8")
            created_files.append(GUARD_CI_REL)

    cand = get_git_candidate(repo_root)
    return {
        "ok": True,
        "mode": "guard",
        "config_path": GUARD_CONFIG_REL,
        "created_files": created_files,
        "skipped_files": skipped_files,
        "with_ci": with_ci,
        "branch": cand["branch"],
        "candidate_sha": cand["candidate_sha"],
        "touched_agents_dir": False,
    }



def _resolve_trusted_override_actor() -> str:
    """Resolve a verifiable actor identity strictly from trusted CI environment variables (never self-asserted CLI args)."""
    if os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true":
        return os.environ.get("GITHUB_ACTOR", "").strip()
    if os.environ.get("CI", "").strip().lower() in {"true", "1"}:
        for env_key in ("GITLAB_USER_LOGIN", "CI_ACTOR", "BUILDKITE_BUILD_CREATOR", "CIRCLE_USERNAME"):
            val = os.environ.get(env_key, "").strip()
            if val:
                return val
    return ""


def _verify_tracked_policy_ref(repo_root: Path | None, policy_ref: str) -> tuple[bool, str]:
    """Verify override_policy_ref points to an existing, Git-tracked repo file explicitly authorizing override."""
    ref = str(policy_ref or "").strip()
    if not ref:
        return False, "override_policy_ref is empty"
    if repo_root is None:
        return False, "repo_root required to verify override_policy_ref"
    root = Path(repo_root).resolve()
    p = (root / ref).resolve()
    try:
        rel_posix = p.relative_to(root).as_posix()
    except ValueError:
        return False, f"override_policy_ref {ref!r} escapes repository root"
    if not p.is_file():
        return False, f"override_policy_ref {ref!r} does not exist"
    cand = get_git_candidate(root)
    if cand.get("is_git"):
        ls = _run_git(root, "ls-files", "--error-unmatch", rel_posix)
        if ls.returncode != 0:
            return False, f"override_policy_ref {ref!r} is not tracked in Git"
        diff = _run_git(root, "diff", "--name-only", "HEAD", "--", rel_posix)
        if diff.returncode == 0 and diff.stdout.strip():
            return False, f"override_policy_ref {ref!r} has uncommitted local modifications"
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as exc:
        return False, f"override_policy_ref {ref!r} is unreadable: {exc}"
    if p.suffix.lower() == ".json":
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            return False, f"override_policy_ref {ref!r} is invalid JSON: {exc}"
        if not isinstance(obj, dict) or obj.get("allow_cmd_override") is not True:
            return False, f"override_policy_ref {ref!r} does not explicitly set allow_cmd_override=true"
    else:
        if "allow_cmd_override: true" not in raw.lower() and "allow_cmd_override=true" not in raw.lower():
            return False, f"override_policy_ref {ref!r} does not contain explicit allow_cmd_override authorization"
    return True, "policy_ref_verified"


def _evaluate_cmd_override_authorization(
    cfg: dict[str, Any],
    *,
    allow_cmd_override: bool,
    override_reason: str,
    actor: str,
    repo_root: Path | None = None,
) -> tuple[bool, str]:
    """Authorize overriding required_verify_cmd strictly from verifiable trusted sources (never self-asserted CLI flags)."""
    if not allow_cmd_override:
        return False, "override not requested"
    if not str(override_reason or "").strip():
        return False, "override_reason must be non-empty"
    if cfg.get("allow_cmd_override") is not True:
        return False, f"{GUARD_CONFIG_REL} does not set allow_cmd_override=true"

    auth_actors = cfg.get("authorized_override_actors")
    policy_ref = str(cfg.get("override_policy_ref") or "").strip()
    has_actor_policy = isinstance(auth_actors, list) and bool(auth_actors)
    if not has_actor_policy and not policy_ref:
        return False, f"{GUARD_CONFIG_REL} requires authorized_override_actors or override_policy_ref to permit overrides"

    if has_actor_policy:
        allowed_norm = {str(a).strip().lower() for a in auth_actors if str(a).strip()}
        trusted_actor = _resolve_trusted_override_actor()
        if not trusted_actor:
            return (
                False,
                f"self-asserted actor {actor!r} cannot authorize required_verify_cmd override without verifiable trusted CI actor identity",
            )
        if trusted_actor.lower() not in allowed_norm:
            return False, f"trusted actor {trusted_actor!r} is not listed in authorized_override_actors"
        if str(actor or "").strip() and str(actor).strip().lower() != trusted_actor.lower():
            return False, f"claimed actor {actor!r} does not match trusted actor {trusted_actor!r}"

    if policy_ref:
        pol_ok, pol_why = _verify_tracked_policy_ref(repo_root, policy_ref)
        if not pol_ok:
            return False, pol_why

    return True, "authorized"


def verify_guard(
    repo_root: Path,
    *,
    cmd: str | None = None,
    receipt_path: str | None = None,
    session_id: str | None = None,
    actor: str | None = None,
    timeout: int | None = None,
    allow_cmd_override: bool = False,
    override_reason: str = "",
) -> dict[str, Any]:
    """Run verification command (or config default/required verify cmd) and emit candidate-bound receipt under `.forge-guard/`."""
    repo_root = Path(repo_root).resolve()
    cfg, cfg_err = _load_guard_config_strict(repo_root)
    if cfg_err is not None:
        return {
            "ok": False,
            "passed": False,
            "error": "INVALID_GUARD_CONFIG",
            "message": f"Malformed {GUARD_CONFIG_REL}: {cfg_err}",
        }
    default_cfg_cmd = str(cfg.get("default_verify_cmd") or "").strip()
    required_cfg_cmd = str(cfg.get("required_verify_cmd") or "").strip()
    if not required_cfg_cmd and default_cfg_cmd and cfg.get("allow_cmd_override") is False:
        required_cfg_cmd = default_cfg_cmd

    eff_cmd = str(cmd or "").strip()
    used_default_verify_cmd = False
    cmd_override_used = False
    clean_override_reason = str(override_reason or "").strip()
    if not eff_cmd:
        eff_cmd = required_cfg_cmd or default_cfg_cmd
        used_default_verify_cmd = bool(eff_cmd)
    elif required_cfg_cmd and eff_cmd != required_cfg_cmd:
        caller_actor = (actor if actor is not None else os.environ.get("FORGE_ACTOR", "")).strip()
        auth_ok, auth_why = _evaluate_cmd_override_authorization(
            cfg,
            allow_cmd_override=allow_cmd_override,
            override_reason=clean_override_reason,
            actor=caller_actor,
            repo_root=repo_root,
        )
        if not auth_ok:
            return {
                "ok": False,
                "passed": False,
                "error": "UNAUTHORIZED_VERIFY_CMD_OVERRIDE",
                "message": (
                    f"--cmd {eff_cmd!r} differs from required verify command {required_cfg_cmd!r} "
                    f"in {GUARD_CONFIG_REL}: {auth_why}"
                ),
            }
        cmd_override_used = True
    if not eff_cmd:
        return {
            "ok": False,
            "passed": False,
            "error": "EMPTY_VERIFY_CMD",
            "message": "--cmd must be a non-empty command string (or configure default_verify_cmd/required_verify_cmd in .forge-guard/config.json)",
        }
    cmd = eff_cmd

    target_receipt = _resolve_path(repo_root, receipt_path, GUARD_RECEIPT_REL)
    cand = get_git_candidate(repo_root)
    tree_digest_before = compute_tree_digest(repo_root)
    impl_session = (session_id if session_id is not None else os.environ.get("FORGE_SESSION_ID", "")).strip()
    impl_actor = (actor if actor is not None else os.environ.get("FORGE_ACTOR", "")).strip()

    t0 = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        exit_code = proc.returncode
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = 124
        stdout = (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
        stderr = (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
    duration_sec = round(time.monotonic() - t0, 4)

    tree_digest_after = compute_tree_digest(repo_root)
    mutated_tree = tree_digest_after != tree_digest_before
    passed = (exit_code == 0) and not timed_out

    receipt: dict[str, Any] = {
        "schema_version": GUARD_SCHEMA_VERSION,
        "mode": "guard",
        "cmd": cmd,
        "exit_code": exit_code,
        "passed": passed,
        "timed_out": timed_out,
        "candidate_sha": cand["candidate_sha"],
        "branch": cand["branch"],
        "tree_digest": tree_digest_after,
        "tree_mutated_during_verify": mutated_tree,
        "implement_session_id": impl_session,
        "actor": impl_actor,
        "duration_sec": duration_sec,
        "stdout_sha256": _sha256_text(stdout),
        "stderr_sha256": _sha256_text(stderr),
        "stdout_tail": stdout[-2000:],
        "stderr_tail": stderr[-2000:],
        "required_verify_cmd": required_cfg_cmd,
        "cmd_override": cmd_override_used,
        "override_reason": clean_override_reason if cmd_override_used else "",
        "created_at": _utc_now_iso(),
    }
    _write_json_atomic(target_receipt, receipt)

    rel_receipt = (
        target_receipt.relative_to(repo_root).as_posix()
        if target_receipt.is_relative_to(repo_root)
        else str(target_receipt)
    )
    return {
        "ok": passed,
        "receipt_path": rel_receipt,
        "used_default_verify_cmd": used_default_verify_cmd,
        **receipt,
    }


def _has_blocking_findings(findings: Any) -> list[str]:
    if not isinstance(findings, list):
        return []
    blockers: list[str] = []
    for item in findings:
        if isinstance(item, dict):
            sev = str(item.get("severity", "")).upper().strip()
            status = str(item.get("status", "open")).lower().strip()
            if sev in {"P0", "P1"} and status not in {"resolved", "waived", "closed"}:
                blockers.append(f"{sev}: {item.get('message', '')}".strip(": "))
        elif isinstance(item, str):
            upper = item.upper().lstrip()
            if upper.startswith("P0") or upper.startswith("P1"):
                blockers.append(item)
    return blockers


def check_guard(
    repo_root: Path,
    *,
    receipt_path: str | None = None,
    review_file: str | None = None,
    require_review: bool | None = None,
    reviewer_session_id: str | None = None,
) -> dict[str, Any]:
    """Validate receipt freshness and optional/required independent review (read-only)."""
    repo_root = Path(repo_root).resolve()
    errors: list[str] = []
    reason_codes: list[str] = []
    cfg, cfg_err = _load_guard_config_strict(repo_root)
    if cfg_err is not None:
        errors.append(f"Malformed {GUARD_CONFIG_REL}: {cfg_err}")
        reason_codes.append("INVALID_GUARD_CONFIG")
    config_require_review = bool(cfg.get("require_independent_review", False))
    effective_require_review = config_require_review if require_review is None else bool(require_review)
    required_cfg_cmd = str(cfg.get("required_verify_cmd") or "").strip()
    if not required_cfg_cmd and str(cfg.get("default_verify_cmd") or "").strip() and cfg.get("allow_cmd_override") is False:
        required_cfg_cmd = str(cfg.get("default_verify_cmd") or "").strip()

    target_receipt = _resolve_path(repo_root, receipt_path, GUARD_RECEIPT_REL)
    cand = get_git_candidate(repo_root)
    current_digest = compute_tree_digest(repo_root)

    receipt, err = _load_json_object(target_receipt)
    if receipt is None:
        errors.append(err or "Missing receipt")
        reason_codes.append("MISSING_RECEIPT")
        return {
            "ok": False,
            "mode": "guard",
            "candidate_sha": cand["candidate_sha"],
            "branch": cand["branch"],
            "tree_digest": current_digest,
            "errors": errors,
            "reason_codes": reason_codes,
        }

    if receipt.get("schema_version") != GUARD_SCHEMA_VERSION:
        errors.append(f"Unsupported receipt schema_version: {receipt.get('schema_version')!r}")
        reason_codes.append("INVALID_RECEIPT_SCHEMA")

    if not receipt.get("passed") or receipt.get("exit_code") != 0:
        errors.append(f"Verification receipt did not pass (exit_code={receipt.get('exit_code')!r})")
        reason_codes.append("RECEIPT_FAILED")

    rec_sha = str(receipt.get("candidate_sha") or "")
    if rec_sha != cand["candidate_sha"]:
        errors.append(
            f"Stale receipt: receipt candidate_sha={rec_sha or '<none>'} != current HEAD={cand['candidate_sha'] or '<none>'}"
        )
        reason_codes.append("STALE_RECEIPT_HEAD_MISMATCH")

    rec_digest = str(receipt.get("tree_digest") or "")
    if not rec_digest or rec_digest != current_digest:
        errors.append("Stale receipt: working tree digest changed since verification ran")
        reason_codes.append("STALE_RECEIPT_TREE_DIRTY")

    if required_cfg_cmd:
        rec_cmd = str(receipt.get("cmd") or "").strip()
        if rec_cmd != required_cfg_cmd:
            auth_ok, auth_why = _evaluate_cmd_override_authorization(
                cfg,
                allow_cmd_override=bool(receipt.get("cmd_override")),
                override_reason=str(receipt.get("override_reason") or ""),
                actor=str(receipt.get("actor") or ""),
            )
            if not auth_ok:
                errors.append(
                    f"Mandatory verify command mismatch: receipt cmd={rec_cmd!r} != required_verify_cmd={required_cfg_cmd!r} ({auth_why})"
                )
                reason_codes.append("UNAUTHORIZED_VERIFY_CMD_OVERRIDE")

    review_checked = False
    review_verdict = ""
    review_independence_status = "NOT_CHECKED"
    if review_file or effective_require_review:
        if not review_file:
            source_hint = ".forge-guard/config.json (require_independent_review=true)" if config_require_review and require_review is None else "--require-review"
            errors.append(f"Independent review required ({source_hint}) but no --review-file provided")
            reason_codes.append("MISSING_REVIEW_FILE")
            review_independence_status = "UNKNOWN"
        else:
            rev_path = _resolve_path(repo_root, review_file, review_file)
            review, r_err = _load_json_object(rev_path)
            if review is None:
                errors.append(r_err or "Invalid review file")
                reason_codes.append("INVALID_REVIEW_FILE")
                review_independence_status = "UNKNOWN"
            else:
                review_checked = True
                review_verdict = str(review.get("verdict") or review.get("status") or "").upper().strip()
                if review_verdict not in {"PASS", "APPROVED", "APPROVE"}:
                    errors.append(f"Review verdict is not PASS/APPROVED: {review_verdict or '<missing>'}")
                    reason_codes.append("REVIEW_NOT_PASSED")

                rev_sha = str(review.get("candidate_sha") or review.get("commit") or "").strip()
                if cand["candidate_sha"]:
                    if not rev_sha:
                        errors.append(
                            f"Unbound review: missing candidate_sha (expected current HEAD={cand['candidate_sha']})"
                        )
                        reason_codes.append("MISSING_REVIEW_CANDIDATE_SHA")
                    elif rev_sha != cand["candidate_sha"]:
                        errors.append(
                            f"Stale review: review candidate_sha={rev_sha} != current HEAD={cand['candidate_sha']}"
                        )
                        reason_codes.append("STALE_REVIEW_HEAD_MISMATCH")

                blockers = _has_blocking_findings(review.get("findings"))
                if blockers:
                    errors.append(f"Review has open blocking finding(s): {'; '.join(blockers)}")
                    reason_codes.append("REVIEW_BLOCKING_FINDINGS")

                impl_session = str(
                    receipt.get("implement_session_id") or review.get("implement_session_id") or ""
                ).strip()
                rev_session = str(
                    reviewer_session_id
                    if reviewer_session_id is not None
                    else (
                        review.get("reviewer_session_id")
                        or review.get("session_id")
                        or os.environ.get("FORGE_REVIEW_SESSION_ID", "")
                    )
                ).strip()
                same_session = bool(impl_session and rev_session and impl_session == rev_session)
                distinct_sessions = bool(impl_session and rev_session and impl_session != rev_session)
                if same_session:
                    errors.append(
                        f"Same-session self-review rejected: implement_session_id == reviewer_session_id ({impl_session})"
                    )
                    reason_codes.append("SAME_SESSION_SELF_REVIEW")

                impl_actor = str(receipt.get("actor") or review.get("implement_actor") or "").strip()
                rev_actor = str(review.get("reviewer") or review.get("actor") or "").strip()
                same_actor = bool(impl_actor and rev_actor and impl_actor.lower() == rev_actor.lower())
                distinct_actors = bool(impl_actor and rev_actor and impl_actor.lower() != rev_actor.lower())
                if same_actor and not distinct_sessions:
                    errors.append(f"Same-actor self-review rejected: actor == reviewer ({impl_actor})")
                    reason_codes.append("SAME_ACTOR_SELF_REVIEW")

                if same_session or (same_actor and not distinct_sessions):
                    review_independence_status = "SELF_REVIEW"
                elif distinct_sessions or distinct_actors:
                    review_independence_status = "PROVEN"
                else:
                    review_independence_status = "UNKNOWN"
                    errors.append(
                        "Review independence UNKNOWN: cannot prove distinct reviewer identity/session against implementer "
                        "(provide distinct reviewer_session_id/implement_session_id or distinct reviewer/actor)"
                    )
                    reason_codes.append("REVIEW_INDEPENDENCE_UNKNOWN")

    return {
        "ok": not errors,
        "mode": "guard",
        "candidate_sha": cand["candidate_sha"],
        "branch": cand["branch"],
        "tree_digest": current_digest,
        "receipt_path": str(target_receipt),
        "effective_require_review": effective_require_review,
        "review_checked": review_checked,
        "review_verdict": review_verdict,
        "review_independence_status": review_independence_status,
        "errors": errors,
        "reason_codes": reason_codes,
    }


def _detect_guard_action(argv: list[str]) -> str:
    skip_next = False
    for tok in argv:
        if skip_next:
            skip_next = False
            continue
        if tok == "--":
            break
        if tok in _GUARD_OPTIONS_WITH_VALUES:
            skip_next = True
            continue
        if tok.startswith("--") and "=" in tok:
            continue
        if tok in _GUARD_ACTIONS:
            return tok
    return ""


def build_parser(prog: str = "proto.py guard") -> argparse.ArgumentParser:
    parser = cli_schema._CliArgumentParser(
        prog=prog,
        description="Stateless lightweight Forge guard (never mutates .agents/ state or switches branches).",
        command="guard",
    )
    parser.add_argument(
        "--repo-root",
        default=str(Path.cwd()),
        help="Repository root directory (default: cwd)",
    )
    parser.add_argument(
        "--schema",
        action="store_true",
        dest="schema_output",
        help="Print command schema JSON and exit",
    )
    sub = parser.add_subparsers(dest="action", required=True)
    repo_root_kwargs: dict[str, Any] = {
        "default": argparse.SUPPRESS,
        "help": "Repository root directory (default: cwd)",
    }

    p_init = sub.add_parser(
        "init",
        description="Initialize lightweight guard config under .forge-guard/ (stateless; never touches .agents/).",
        help="Initialize lightweight guard config under .forge-guard/",
    )
    p_init.add_argument("--repo-root", **repo_root_kwargs)
    p_init.add_argument("--with-ci", action="store_true", help="Also generate .github/workflows/forge-guard.yml")
    p_init.add_argument("--verify-cmd", default="", help="Optional default verify command to record")
    p_init.add_argument(
        "--require-review",
        action="store_true",
        help="Require independent review by default in .forge-guard/config.json",
    )
    p_init.add_argument("--force", action="store_true", help="Overwrite existing guard config/workflow")
    p_init.add_argument("--json", action="store_true", dest="as_json", help="JSON output")
    p_init.add_argument("--schema", action="store_true", dest="schema_output", help="Print command schema JSON and exit")
    p_init._command_name = "guard init"

    p_verify = sub.add_parser(
        "verify",
        description="Run verification command and emit candidate-bound receipt under .forge-guard/.",
        help="Run verification command and emit candidate-bound receipt",
    )
    p_verify.add_argument("--repo-root", **repo_root_kwargs)
    p_verify.add_argument(
        "--cmd",
        default="",
        help="Verification command to execute (falls back to default_verify_cmd in .forge-guard/config.json)",
    )
    p_verify.add_argument("--receipt", default=None, help=f"Receipt output path (default: {GUARD_RECEIPT_REL})")
    p_verify.add_argument("--session-id", default=None, help="Implementer session ID for self-review prevention")
    p_verify.add_argument("--actor", default=None, help="Implementer actor identifier")
    p_verify.add_argument("--timeout", type=int, default=None, help="Optional timeout in seconds")
    p_verify.add_argument("--allow-cmd-override", action="store_true", help="Allow authorized override of required_verify_cmd")
    p_verify.add_argument("--override-reason", default="", help="Reason recorded when --allow-cmd-override is used")
    p_verify.add_argument("--json", action="store_true", dest="as_json", help="JSON output")
    p_verify.add_argument("--schema", action="store_true", dest="schema_output", help="Print command schema JSON and exit")
    p_verify._command_name = "guard verify"

    p_check = sub.add_parser(
        "check",
        description="Validate fresh receipt and independent review status (read-only).",
        help="Validate fresh receipt and independent review status",
    )
    p_check.add_argument("--repo-root", **repo_root_kwargs)
    p_check.add_argument("--receipt", default=None, help=f"Receipt path (default: {GUARD_RECEIPT_REL})")
    p_check.add_argument("--review-file", default=None, help="Optional independent review JSON file")
    p_check.add_argument(
        "--require-review",
        action="store_true",
        default=None,
        help="Fail if --review-file is omitted (defaults to .forge-guard/config.json require_independent_review)",
    )
    p_check.add_argument(
        "--no-require-review",
        action="store_false",
        dest="require_review",
        help="Override config require_independent_review=true for this check",
    )
    p_check.add_argument("--reviewer-session-id", default=None, help="Override reviewer session ID")
    p_check.add_argument("--json", action="store_true", dest="as_json", help="JSON output")
    p_check.add_argument("--schema", action="store_true", dest="schema_output", help="Print command schema JSON and exit")
    p_check._command_name = "guard check"
    return parser


def emit_schema(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    action = _detect_guard_action(raw_argv)
    if action:
        parser = build_parser()
        sub_action = cli_schema._subparsers_action(parser)
        subparser = sub_action.choices.get(action) if sub_action is not None else None
        if subparser is not None:
            schema = cli_schema._schema_for_subparser(f"guard {action}", subparser)
            print(json.dumps(schema, ensure_ascii=False, indent=2))
            return 0
    routes = {
        "init": ("guard init", "Initialize lightweight guard config under .forge-guard/"),
        "verify": ("guard verify", "Run verification command and emit candidate-bound receipt"),
        "check": ("guard check", "Validate fresh receipt and independent review status"),
    }
    schema = cli_schema._schema_for_group(
        "guard",
        routes,
        "Stateless lightweight guard (never mutates authoritative state).",
    )
    print(json.dumps(schema, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    cli_schema._JSON_MODE = any(tok in ("--json", "--json-output") for tok in raw_argv)
    if "--schema" in raw_argv:
        return emit_schema(raw_argv)
    parser = build_parser()
    args = parser.parse_args(raw_argv)

    repo_root = Path(args.repo_root).resolve()

    if args.action == "init":
        res = init_guard(
            repo_root,
            with_ci=args.with_ci,
            verify_cmd=args.verify_cmd,
            require_independent_review=args.require_review,
            force=args.force,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(
                f"[forge:guard] init OK | created={','.join(res['created_files']) or '-'} "
                f"skipped={','.join(res['skipped_files']) or '-'} branch={res['branch'] or 'detached'}"
            )
        return 0

    if args.action == "verify":
        res = verify_guard(
            repo_root,
            cmd=args.cmd,
            receipt_path=args.receipt,
            session_id=args.session_id,
            actor=args.actor,
            timeout=args.timeout,
            allow_cmd_override=args.allow_cmd_override,
            override_reason=args.override_reason,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            tag = "PASS" if res.get("passed") else f"FAIL (exit={res.get('exit_code')})"
            print(
                f"[forge:guard] verify {tag} | sha={str(res.get('candidate_sha', ''))[:12] or '-'} "
                f"receipt={res.get('receipt_path', '-')}"
            )
        return 0 if res.get("ok") else int(res.get("exit_code") or 1)

    if args.action == "check":
        res = check_guard(
            repo_root,
            receipt_path=args.receipt,
            review_file=args.review_file,
            require_review=args.require_review,
            reviewer_session_id=args.reviewer_session_id,
        )
        if args.as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif res["ok"]:
            rev = f" review={res['review_verdict']}" if res["review_checked"] else ""
            print(
                f"[forge:guard] check OK | sha={str(res.get('candidate_sha', ''))[:12] or '-'}{rev}"
            )
        else:
            print("[forge:guard] check FAIL:")
            for msg in res["errors"]:
                print(f"  - {msg}")
        return 0 if res["ok"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
