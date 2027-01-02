"""On-demand Git integration branch lifecycle, trusted delivery projection, and deterministic main sync.

Implements Forge wf0ew6 Milestone M2:
- On-demand `dev/goal/<goal_id>` branch creation from latest trusted `main` via native Git CAS
- Idempotent recovery, branch-bound Goal identity, and guarded cleanup
- Programmatic trusted delivery projection `P` with merge DAG ancestry `[M, C]` and exact product-tree equality
- Deterministic `main` sync (`M0 -> M1`) with conflict detection and candidate revalidation
- Conditional CAS landing to `main` (failing closed on `STALE_MAIN_BASE`) and idempotent archive-only sync

Stdlib-only, zero external dependencies. Never inspects environment variables for tokens/secrets.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if __package__:
    from . import config_policy, release_ops, state_store, verify_signals
else:
    import importlib.util as _importlib_util
    from pathlib import Path as _Path

    def _load_sibling(_name: str):
        _p = _Path(__file__).resolve().with_name(f"{_name}.py")
        _spec = _importlib_util.spec_from_file_location(f"forge_lib_{_name}", _p)
        if _spec is None or _spec.loader is None:
            raise ImportError(f"Unable to load {_name} from {_p}")
        _mod = _importlib_util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod

    config_policy = _load_sibling("config_policy")
    release_ops = _load_sibling("release_ops")
    verify_signals = _load_sibling("verify_signals")
    state_store = _load_sibling("state_store")


GOAL_ID_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
ZERO_OID = "0" * 40
PROJECTION_TRAILER_HEADER = "Forge-Delivery-Projection"
PROJECTION_VERSION = "v1"

# Explicit branch-mutable state paths stripped/neutralized when projecting a Goal branch onto main.
# Product code, tests, configs, controller scripts, and `.agents/archive/**` are NEVER stripped.
BRANCH_MUTABLE_EXACT_PATHS = frozenset({
    ".agents/coordination.json",
    ".agents/lock.json",
})
BRANCH_MUTABLE_PREFIXES = (
    ".agents/goals/",
    ".agents/current/",
)


def _git(
    repo_root: Path,
    *args: str,
    env: dict[str, str] | None = None,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    run_env = os.environ.copy()
    if env:
        run_env.update(env)
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        input=input_bytes,
        capture_output=True,
        env=run_env,
        check=False,
    )


def _git_text(repo_root: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    run_env = os.environ.copy()
    if env:
        run_env.update(env)
    return subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=run_env,
        check=False,
    )


def validate_goal_id_segment(goal_id: str) -> bool:
    gid = str(goal_id or "").strip()
    if not gid or ".." in gid or "/" in gid or "\\" in gid:
        return False
    return bool(GOAL_ID_SEGMENT_RE.fullmatch(gid))


def is_branch_mutable_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").removeprefix("./")
    if norm in BRANCH_MUTABLE_EXACT_PATHS:
        return True
    return any(norm.startswith(prefix) for prefix in BRANCH_MUTABLE_PREFIXES)


def is_archive_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").removeprefix("./")
    return norm.startswith(".agents/archive/")


def _rev_parse(repo_root: Path, ref: str) -> str | None:
    p = _git_text(repo_root, "rev-parse", "--verify", f"{ref}^{{commit}}")
    if p.returncode != 0:
        return None
    return p.stdout.strip() or None


def _current_branch_name(repo_root: Path) -> str | None:
    p = _git_text(repo_root, "symbolic-ref", "--quiet", "--short", "HEAD")
    if p.returncode != 0:
        return None
    return p.stdout.strip() or None


def _remote_exists(repo_root: Path, remote: str) -> bool:
    if not remote:
        return False
    p = _git_text(repo_root, "remote", "get-url", remote)
    return p.returncode == 0


def _ls_remote_head(repo_root: Path, remote: str, branch: str) -> str | None:
    if not remote or not _remote_exists(repo_root, remote):
        return None
    p = _git_text(repo_root, "ls-remote", "--heads", remote, f"refs/heads/{branch}")
    if p.returncode != 0:
        return None
    for line in p.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == f"refs/heads/{branch}":
            return parts[0]
    return None


def _read_blob_at_ref(repo_root: Path, ref: str, rel_path: str) -> bytes | None:
    p = _git(repo_root, "show", f"{ref}:{rel_path}")
    if p.returncode != 0:
        return None
    return p.stdout


def _read_json_at_ref(repo_root: Path, ref: str, rel_path: str) -> dict[str, Any] | None:
    raw = _read_blob_at_ref(repo_root, ref, rel_path)
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _list_tree_entries(repo_root: Path, ref: str, prefix: str = "") -> dict[str, tuple[str, str]]:
    """Return {path: (mode, blob_sha)} for all blobs in ref's tree (optionally filtered by prefix)."""
    args = ["ls-tree", "-r", "-z", ref]
    if prefix:
        args.extend(["--", prefix])
    p = _git(repo_root, *args)
    if p.returncode != 0:
        return {}
    entries: dict[str, tuple[str, str]] = {}
    for chunk in p.stdout.split(b"\x00"):
        if not chunk:
            continue
        meta_b, _, path_b = chunk.partition(b"\t")
        meta = meta_b.decode("utf-8", errors="replace").split()
        if len(meta) >= 3 and meta[1] == "blob":
            rel = path_b.decode("utf-8", errors="replace")
            entries[rel] = (meta[0], meta[2])
    return entries


def compute_product_tree_digest(repo_root: Path, ref: str) -> str:
    """Compute deterministic SHA-256 over all non-branch-mutable, non-archive tree entries at `ref`."""
    entries = _list_tree_entries(repo_root, ref)
    h = hashlib.sha256()
    for rel in sorted(entries.keys()):
        if is_branch_mutable_path(rel) or is_archive_path(rel):
            continue
        mode, blob_sha = entries[rel]
        h.update(f"{mode} {blob_sha} {rel}\n".encode("utf-8"))
    return h.hexdigest()


def _coord_goals_map(coord: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(coord, dict):
        return {}
    g = coord.get("active_goals")
    if isinstance(g, dict):
        return g
    g2 = coord.get("goals")
    return g2 if isinstance(g2, dict) else {}


def _is_active_lease(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    st = str(entry.get("state") or entry.get("status") or "").strip().upper()
    return st == "ACTIVE"


def build_neutral_coordination_payload(fencing_token: int = 1, max_concurrency: int = 1) -> dict[str, Any]:
    return {
        "active_goals": {},
        "artifacts": {},
        "committed_tx_ids": [],
        "committed_tx_meta": {},
        "conflict_history": [],
        "fencing_token": max(1, int(fencing_token)),
        "frozen_units": {},
        "goal_commits": {},
        "integration_queue": [],
        "leases": {},
        "max_concurrency": max(1, int(max_concurrency)),
        "plan_revision": 1,
        "plan_revisions": [],
        "resources": {},
        "schema_version": 1,
        "umbrellas": {},
    }


def parse_projection_trailers(commit_msg: str) -> dict[str, str]:
    trailers: dict[str, str] = {}
    for line in commit_msg.splitlines():
        if ":" not in line:
            continue
        k, _, v = line.partition(":")
        key = k.strip()
        if key.startswith("Forge-"):
            trailers[key] = v.strip()
    return trailers


def is_delivery_projection_commit(repo_root: Path, ref: str) -> bool:
    p = _git_text(repo_root, "show", "-s", "--format=%B", ref)
    if p.returncode != 0:
        return False
    trailers = parse_projection_trailers(p.stdout)
    return trailers.get(PROJECTION_TRAILER_HEADER) == PROJECTION_VERSION


def _is_ancestor(repo_root: Path, ancestor: str, descendant: str) -> bool:
    p = _git_text(repo_root, "merge-base", "--is-ancestor", ancestor, descendant)
    return p.returncode == 0


def start_goal_branch(
    repo_root: Path,
    goal_id: str,
    *,
    base_branch: str = "main",
    remote: str = "origin",
    worktree_path: Path | None = None,
    branch_prefix: str = "dev/goal/",
) -> dict[str, Any]:
    """Create (or idempotently recover) an on-demand Goal branch `dev/goal/<goal_id>` from latest trusted `main`."""
    gid = str(goal_id or "").strip()
    if not validate_goal_id_segment(gid):
        return {"ok": False, "code": "INVALID_GOAL_ID", "message": f"Invalid goal_id segment: {gid!r}"}

    branch = f"{branch_prefix}{gid}"
    use_remote = bool(remote and _remote_exists(repo_root, remote))

    if use_remote:
        _git_text(repo_root, "fetch", "--no-tags", remote, base_branch)
        base_sha = _rev_parse(repo_root, f"refs/remotes/{remote}/{base_branch}") or _rev_parse(
            repo_root, f"refs/heads/{base_branch}"
        )
    else:
        base_sha = _rev_parse(repo_root, f"refs/heads/{base_branch}")

    if not base_sha:
        return {
            "ok": False,
            "code": "BASE_BRANCH_NOT_FOUND",
            "message": f"Base branch {base_branch!r} not found in repository",
        }

    # Ensure base branch does not have an active/unneutralized foreign goal? (Main can be neutral or legacy)
    local_sha = _rev_parse(repo_root, f"refs/heads/{branch}")
    remote_sha = _ls_remote_head(repo_root, remote, branch) if use_remote else None

    recovered = False
    created = False

    if remote_sha and not local_sha:
        _git_text(repo_root, "fetch", "--no-tags", remote, f"refs/heads/{branch}:refs/heads/{branch}")
        local_sha = _rev_parse(repo_root, f"refs/heads/{branch}")
        recovered = True

    if local_sha:
        # Check whether existing branch belongs to a different active Goal
        coord = _read_json_at_ref(repo_root, local_sha, ".agents/coordination.json")
        if isinstance(coord, dict):
            goals = _coord_goals_map(coord)
            foreign_current = [
                g
                for g, entry in goals.items()
                if g != gid
                and isinstance(entry, dict)
                and str(entry.get("status") or "").upper() in state_store.CURRENT_GOAL_STATUSES
            ]
            if foreign_current:
                return {
                    "ok": False,
                    "code": "GOAL_BRANCH_CONFLICT",
                    "branch": branch,
                    "message": f"Existing branch {branch!r} has active foreign Goal(s): {foreign_current}",
                }
        recovered = True
        head_sha = local_sha
        if use_remote and not remote_sha:
            # Resume interrupted creation: push with empty-remote CAS
            push_p = _git_text(
                repo_root,
                "push",
                f"--force-with-lease=refs/heads/{branch}:",
                remote,
                f"refs/heads/{branch}:refs/heads/{branch}",
            )
            if push_p.returncode != 0:
                # Another worker may have pushed concurrently; fetch & verify
                remote_sha = _ls_remote_head(repo_root, remote, branch)
                if not remote_sha:
                    return {
                        "ok": False,
                        "code": "REMOTE_BRANCH_CREATE_FAILED",
                        "branch": branch,
                        "message": push_p.stderr.strip() or push_p.stdout.strip(),
                    }
    else:
        # Atomic local ref creation via Git CAS (expected old OID = ZERO_OID)
        upd = _git_text(repo_root, "update-ref", f"refs/heads/{branch}", base_sha, ZERO_OID)
        if upd.returncode != 0:
            # Concurrent local creation race -> recover idempotently
            existing = _rev_parse(repo_root, f"refs/heads/{branch}")
            if not existing:
                return {
                    "ok": False,
                    "code": "BRANCH_CREATE_CAS_FAILED",
                    "branch": branch,
                    "message": upd.stderr.strip(),
                }
            head_sha = existing
            recovered = True
        else:
            head_sha = base_sha
            created = True
            if use_remote:
                push_p = _git_text(
                    repo_root,
                    "push",
                    f"--force-with-lease=refs/heads/{branch}:",
                    remote,
                    f"refs/heads/{branch}:refs/heads/{branch}",
                )
                if push_p.returncode != 0:
                    # Remote already created concurrently — reconcile cleanly
                    r_sha = _ls_remote_head(repo_root, remote, branch)
                    if r_sha:
                        _git_text(repo_root, "fetch", "--no-tags", remote, f"refs/heads/{branch}:refs/heads/{branch}")
                        head_sha = _rev_parse(repo_root, f"refs/heads/{branch}") or head_sha
                        created = False
                        recovered = True
                    else:
                        return {
                            "ok": False,
                            "code": "REMOTE_BRANCH_CREATE_FAILED",
                            "branch": branch,
                            "message": push_p.stderr.strip() or push_p.stdout.strip(),
                        }

    wt_out = ""
    if worktree_path is not None:
        wt = Path(worktree_path).resolve()
        if wt.exists() and (wt / ".git").exists():
            wt_br = _current_branch_name(wt)
            if wt_br != branch:
                return {
                    "ok": False,
                    "code": "WORKTREE_BRANCH_MISMATCH",
                    "branch": branch,
                    "worktree_path": str(wt),
                    "message": f"Existing worktree at {wt} is on {wt_br!r}, expected {branch!r}",
                }
            wt_out = str(wt)
        else:
            wt.parent.mkdir(parents=True, exist_ok=True)
            add_p = _git_text(repo_root, "worktree", "add", str(wt), branch)
            if add_p.returncode != 0:
                return {
                    "ok": False,
                    "code": "WORKTREE_ADD_FAILED",
                    "branch": branch,
                    "message": add_p.stderr.strip() or add_p.stdout.strip(),
                }
            wt_out = str(wt)

    return {
        "ok": True,
        "goal_id": gid,
        "branch": branch,
        "base_branch": base_branch,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "created": created,
        "recovered": recovered,
        "worktree_path": wt_out,
    }


def _hash_object_blob(repo_root: Path, data: bytes) -> str:
    p = _git(repo_root, "hash-object", "-w", "--stdin", input_bytes=data)
    if p.returncode != 0:
        raise RuntimeError(f"git hash-object failed: {p.stderr.decode('utf-8', errors='replace')}")
    return p.stdout.decode("utf-8").strip()



def _has_failing_rc_in_obj(obj: Any) -> list[str]:
    """Detect non-zero exit codes / failed>0 / status=FAIL beneath a PASS claim (stdlib-only)."""
    findings: list[str] = []
    fn = getattr(verify_signals, "_failing_rc_signals", None)
    if callable(fn):
        try:
            res = fn(obj)
            if isinstance(res, list):
                findings.extend(str(x) for x in res if x)
        except Exception:
            pass
    # Also explicitly scan nested dicts/lists for status=FAIL/ERROR/PARTIAL or *_rc!=0 / failed>0
    def _walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            if node.get("expected_failure") is True or node.get("negative_test") is True:
                return
            for k, v in node.items():
                kp = f"{path}.{k}" if path else str(k)
                kl = str(k).lower()
                if (kl in {"exit_code", "returncode", "rc"} or kl.endswith("_rc")) and isinstance(v, int) and not isinstance(v, bool) and v != 0:
                    msg = f"{kp}={v}"
                    if msg not in findings:
                        findings.append(msg)
                elif kl == "failed" and isinstance(v, int) and not isinstance(v, bool) and v > 0:
                    msg = f"{kp}={v}"
                    if msg not in findings:
                        findings.append(msg)
                elif kl == "status" and isinstance(v, str) and v.strip().upper() in {"FAIL", "FAILED", "ERROR", "BLOCKED", "PARTIAL", "PARTIAL_WITH_GAPS"}:
                    msg = f"{kp}={v.strip()}"
                    if msg not in findings:
                        findings.append(msg)
                else:
                    _walk(v, kp)
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                _walk(item, f"{path}[{idx}]")
    _walk(obj, "")
    return findings


def _run_authoritative_release_gate(repo_root: Path, c_sha: str) -> list[str]:
    """Execute the single authoritative production release gate (`check_invariants(require_release=True)`)
    against immutable candidate commit `c_sha` in an isolated detached worktree.

    Guarantees 100% convergence across projection build, projection verify, `verify-diff`,
    `conditional_land_projection`, `archive_goal_to_main`, and CI `protocol-gate`.
    """
    with tempfile.TemporaryDirectory(prefix="forge-relgate-") as tmpdir:
        wt_c = Path(tmpdir) / "wt"
        # Disable autocrlf so Windows Git does not rewrite LF->CRLF and break evidence SHA-256 checks.
        add_p = _git_text(repo_root, "-c", "core.autocrlf=false", "worktree", "add", "--detach", "--quiet", str(wt_c), c_sha)
        if add_p.returncode != 0:
            return [f"RELEASE_GATE_WORKTREE_FAILED: {add_p.stderr.strip() or add_p.stdout.strip()}"]
        try:
            proto_mod = sys.modules.get("proto")
            check_fn = getattr(proto_mod, "check_invariants", None) if proto_mod is not None else None
            if callable(check_fn):
                return list(check_fn(wt_c, require_release=True, require_verify_proof=True))
            proto_py = Path(__file__).resolve().parents[1] / "proto.py"
            if not proto_py.is_file():
                return [f"RELEASE_GATE_PROTO_NOT_FOUND: {proto_py}"]
            proc = subprocess.run(
                [sys.executable, str(proto_py), "--repo-root", str(wt_c), "check", "--require-release"],
                cwd=wt_c,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if proc.returncode == 0:
                return []
            lines = [
                ln.strip()
                for ln in (proc.stdout + "\n" + proc.stderr).splitlines()
                if ln.strip() and not ln.strip().startswith("[proto] WARN:")
            ]
            return lines or [f"RELEASE_GATE_FAILED: proto check --require-release exited {proc.returncode}"]
        finally:
            _git_text(repo_root, "worktree", "remove", "--force", str(wt_c))
            _git_text(repo_root, "worktree", "prune")



def _run_authoritative_history_gate(repo_root: Path, base_sha: str, c_sha: str) -> list[str]:
    """Execute the single authoritative history gate (`verify_history(base_ref=M, head_ref=C)`)
    from trusted base `M` to immutable candidate `C`.
    """
    proto_mod = sys.modules.get("proto")
    vh_fn = getattr(proto_mod, "verify_history", None) if proto_mod is not None else None
    if callable(vh_fn):
        return list(vh_fn(repo_root, base_ref=base_sha, head_ref=c_sha))
    proto_py = Path(__file__).resolve().parents[1] / "proto.py"
    if not proto_py.is_file():
        return [f"HISTORY_GATE_PROTO_NOT_FOUND: {proto_py}"]
    proc = subprocess.run(
        [sys.executable, str(proto_py), "--repo-root", str(repo_root), "verify-history", "--base", base_sha, "--head", c_sha],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode == 0:
        return []
    lines = [
        ln.strip()
        for ln in (proc.stdout + "\n" + proc.stderr).splitlines()
        if ln.strip() and not ln.strip().startswith("[proto] WARN:")
    ]
    return lines or [f"HISTORY_GATE_FAILED: proto verify-history exited {proc.returncode}"]

def validate_candidate_acceptance_at_ref(
    repo_root: Path,
    goal_id: str,
    candidate_ref: str,
    *,
    base_ref: str = "",
) -> dict[str, Any]:
    """Single authoritative source-candidate acceptance gate shared by build, verify, archive, and CI.

    Checks on the immutable source candidate `C`:
    - `base_ref` (when given) is an ancestor of `C`
    - Goal is ACCEPTED or COMPLETED on `C` with zero other non-archived Goals and zero active leases
    - `RELEASE.json` exists, has no non-PASS top-level verdict, and zero failing exit_code/failed/status signals
    - Exact authoritative production release gate `check_invariants(wt_c, require_release=True, require_verify_proof=True)`
      passes on a detached read-only worktree checked out at `C`.
    """
    c_sha = _rev_parse(repo_root, candidate_ref)
    if not c_sha:
        return {"ok": False, "code": "SOURCE_REF_NOT_FOUND", "errors": [f"SOURCE_REF_NOT_FOUND: {candidate_ref}"]}

    if base_ref:
        m_sha = _rev_parse(repo_root, base_ref)
        if not m_sha:
            return {"ok": False, "code": "BASE_REF_NOT_FOUND", "errors": [f"BASE_REF_NOT_FOUND: {base_ref}"]}
        if not _is_ancestor(repo_root, m_sha, c_sha):
            return {
                "ok": False,
                "code": "BASE_NOT_ANCESTOR_OF_CANDIDATE",
                "errors": ["BASE_NOT_ANCESTOR_OF_CANDIDATE: base M is not an ancestor of candidate C"],
            }

    c_coord = _read_json_at_ref(repo_root, c_sha, ".agents/coordination.json")
    if not isinstance(c_coord, dict):
        return {"ok": False, "code": "MISSING_CANDIDATE_COORDINATION", "errors": ["MISSING_CANDIDATE_COORDINATION"]}

    c_goals = _coord_goals_map(c_coord)
    g_entry = c_goals.get(goal_id)
    if not isinstance(g_entry, dict):
        return {"ok": False, "code": "GOAL_NOT_FOUND_IN_CANDIDATE", "errors": [f"GOAL_NOT_FOUND_IN_CANDIDATE: {goal_id}"]}

    g_status = str(g_entry.get("status") or "").upper()
    if g_status not in {"ACCEPTED", "COMPLETED"}:
        return {
            "ok": False,
            "code": "GOAL_NOT_ACCEPTED",
            "goal_status": g_status,
            "errors": [f"GOAL_NOT_ACCEPTED: {goal_id} status={g_status}"],
        }

    other_goals = [
        (og, str(oe.get("status") or "").upper())
        for og, oe in c_goals.items()
        if og != goal_id and isinstance(oe, dict) and str(oe.get("status") or "").upper() in {"ACTIVE", "PAUSED", "ACCEPTED", "COMPLETED"}
    ]
    if other_goals:
        return {
            "ok": False,
            "code": "UNACCEPTED_GOAL_PIGGYBACK",
            "other_goals": other_goals,
            "errors": [f"UNACCEPTED_GOAL_PIGGYBACK: {other_goals}"],
        }

    active_leases = [lid for lid, le in (c_coord.get("leases") or {}).items() if _is_active_lease(le)]
    if active_leases:
        return {
            "ok": False,
            "code": "ACTIVE_LEASES_PRESENT",
            "active_leases": active_leases,
            "errors": [f"ACTIVE_LEASES_PRESENT: {active_leases}"],
        }

    rel_raw = _read_blob_at_ref(repo_root, c_sha, f".agents/goals/{goal_id}/RELEASE.json")
    if rel_raw is None:
        return {"ok": False, "code": "MISSING_RELEASE_JSON", "errors": [f"MISSING_RELEASE_JSON: .agents/goals/{goal_id}/RELEASE.json"]}
    try:
        rel_obj = json.loads(rel_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"ok": False, "code": "INVALID_RELEASE_JSON", "errors": ["INVALID_RELEASE_JSON"]}
    if not isinstance(rel_obj, dict):
        return {"ok": False, "code": "INVALID_RELEASE_JSON", "errors": ["INVALID_RELEASE_JSON: not an object"]}

    top_verdict = rel_obj.get("verdict")
    verdict_errors = release_ops.validate_release_top_verdict(rel_obj)
    if verdict_errors:
        return {
            "ok": False,
            "code": "CANDIDATE_NOT_PASSED",
            "verdict": top_verdict,
            "errors": [f"CANDIDATE_NOT_PASSED: verdict={top_verdict} ({'; '.join(verdict_errors)})"],
        }

    failing_signals = _has_failing_rc_in_obj(rel_obj)
    if failing_signals:
        return {
            "ok": False,
            "code": "RELEASE_CONTAINS_FAILING_SIGNALS",
            "errors": [f"RELEASE_CONTAINS_FAILING_SIGNALS: {failing_signals[:10]}"],
        }

    # Invoke the single authoritative production release gate against immutable candidate C
    gate_errors = _run_authoritative_release_gate(repo_root, c_sha)
    if gate_errors:
        return {
            "ok": False,
            "code": "RELEASE_GATE_FAILED",
            "errors": gate_errors,
        }

    # Invoke the single authoritative history gate from trusted base M -> candidate C
    if base_ref:
        hist_errors = _run_authoritative_history_gate(repo_root, m_sha, c_sha)
        if hist_errors:
            return {
                "ok": False,
                "code": "HISTORY_GATE_FAILED",
                "errors": hist_errors,
            }

    rel_csha = str(rel_obj.get("candidate") or rel_obj.get("candidate_sha") or c_sha).strip()
    c_product_digest = compute_product_tree_digest(repo_root, c_sha)
    return {
        "ok": True,
        "goal_id": goal_id,
        "candidate_sha": c_sha,
        "release_candidate_sha": rel_csha,
        "product_tree_digest": c_product_digest,
        "evidence_digest": hashlib.sha256(rel_raw).hexdigest(),
        "release_raw": rel_raw,
    }


def verify_archive_only_commit(
    repo_root: Path,
    base_ref: str,
    head_ref: str,
) -> dict[str, Any]:
    """Strictly verify an archive-only commit with cryptographic delivery provenance binding."""
    errors: list[str] = []
    b_sha = _rev_parse(repo_root, base_ref)
    h_sha = _rev_parse(repo_root, head_ref)
    if not b_sha or not h_sha:
        return {"ok": False, "errors": [f"REF_NOT_FOUND: base={base_ref} head={head_ref}"]}

    msg_p = _git_text(repo_root, "show", "-s", "--format=%B", h_sha)
    trailers = parse_projection_trailers(msg_p.stdout)
    declared_gid = trailers.get("Forge-Goal-Id", "").strip()
    source_cand_raw = trailers.get("Forge-Source-Candidate", "").strip()

    base_entries = _list_tree_entries(repo_root, b_sha)
    head_entries = _list_tree_entries(repo_root, h_sha)

    if compute_product_tree_digest(repo_root, b_sha) != compute_product_tree_digest(repo_root, h_sha):
        errors.append("ARCHIVE_ONLY_PRODUCT_DRIFT: archive-only commit modified product tree")

    for rel, b_val in base_entries.items():
        if not is_archive_path(rel):
            if head_entries.get(rel) != b_val:
                errors.append(f"ARCHIVE_ONLY_NON_ARCHIVE_MODIFIED: {rel}")

    for rel in head_entries:
        if not is_archive_path(rel) and rel not in base_entries:
            errors.append(f"ARCHIVE_ONLY_NON_ARCHIVE_ADDED: {rel}")

    base_arch = {k: v for k, v in base_entries.items() if is_archive_path(k)}
    head_arch = {k: v for k, v in head_entries.items() if is_archive_path(k)}
    for rel, b_val in base_arch.items():
        if rel not in head_arch:
            errors.append(f"ARCHIVE_ONLY_DELETED_EXISTING_ARCHIVE: {rel}")
        elif head_arch[rel] != b_val:
            errors.append(f"ARCHIVE_ONLY_MODIFIED_EXISTING_ARCHIVE: {rel}")

    added_arch = sorted(rel for rel in head_arch if rel not in base_arch)
    if added_arch:
        if not declared_gid or not validate_goal_id_segment(declared_gid):
            errors.append("ARCHIVE_ONLY_MISSING_GOAL_ID: archive-only commit adding files must declare valid Forge-Goal-Id")
        else:
            expected_prefix = f".agents/archive/{declared_gid}/"
            for rel in added_arch:
                if not rel.startswith(expected_prefix):
                    errors.append(f"ARCHIVE_ONLY_CROSS_GOAL_WRITE: {rel} outside {expected_prefix}")
            if not source_cand_raw:
                errors.append("ARCHIVE_ONLY_MISSING_SOURCE_CANDIDATE: missing Forge-Source-Candidate trailer")
            else:
                src_sha = _rev_parse(repo_root, source_cand_raw)
                if not src_sha:
                    errors.append(f"ARCHIVE_ONLY_INVALID_SOURCE_CANDIDATE: cannot resolve {source_cand_raw}")
                else:
                    if not _is_ancestor(repo_root, src_sha, b_sha):
                        errors.append(
                            f"ARCHIVE_ONLY_SOURCE_NOT_DELIVERED: source candidate {src_sha[:12]} is not an ancestor of base {b_sha[:12]}"
                        )
                    acc_v = validate_candidate_acceptance_at_ref(repo_root, declared_gid, src_sha)
                    if not acc_v.get("ok"):
                        errors.append(
                            f"ARCHIVE_ONLY_SOURCE_ACCEPTANCE_FAILED: {'; '.join(acc_v.get('errors') or ['validation failed'])}"
                        )
                    src_goal_entries = _list_tree_entries(repo_root, src_sha, f".agents/goals/{declared_gid}")
                    goal_prefix = f".agents/goals/{declared_gid}/"
                    expected_blobs = {
                        f".agents/archive/{declared_gid}/{rel[len(goal_prefix):]}": val
                        for rel, val in src_goal_entries.items()
                        if rel.startswith(goal_prefix)
                    }
                    for rel in added_arch:
                        if rel.startswith(expected_prefix) and head_arch.get(rel) != expected_blobs.get(rel):
                            errors.append(f"ARCHIVE_ONLY_CONTENT_MISMATCH: {rel} does not match delivered source candidate {src_sha[:12]}")

    return {"ok": len(errors) == 0, "errors": errors, "added_files": added_arch}

def build_delivery_projection(
    repo_root: Path,
    goal_id: str,
    *,
    base_ref: str = "main",
    source_ref: str = "HEAD",
    source_branch: str = "",
    projection_branch: str = "",
    archive_on_projection: bool = True,
) -> dict[str, Any]:
    """Programmatically construct a merge-DAG delivery projection commit `P` from `(M, accepted C)`.

    Properties guaranteed by construction:
    - Parents of `P` are `[M, C]` (exact merge ancestry for Git auditability)
    - `compute_product_tree_digest(P) == compute_product_tree_digest(C)` (zero product drift or piggyback)
    - Only explicit `BRANCH_MUTABLE_*` paths are neutralized/stripped on `P`
    - All existing `.agents/archive/**` from `M` are preserved untouched, plus `.agents/archive/<goal_id>/**`
    """
    gid = str(goal_id or "").strip()
    if not validate_goal_id_segment(gid):
        return {"ok": False, "code": "INVALID_GOAL_ID", "message": f"Invalid goal_id: {gid!r}"}

    m_sha = _rev_parse(repo_root, base_ref)
    c_sha = _rev_parse(repo_root, source_ref)
    if not m_sha:
        return {"ok": False, "code": "BASE_REF_NOT_FOUND", "message": f"Cannot resolve base_ref {base_ref!r}"}
    if not c_sha:
        return {"ok": False, "code": "SOURCE_REF_NOT_FOUND", "message": f"Cannot resolve source_ref {source_ref!r}"}

    if not _is_ancestor(repo_root, m_sha, c_sha):
        return {
            "ok": False,
            "code": "BASE_NOT_ANCESTOR_OF_CANDIDATE",
            "base_sha": m_sha,
            "candidate_sha": c_sha,
            "message": "Target main base M is not an ancestor of candidate C; run sync-goal-branch and revalidate first.",
        }

    # Single authoritative source-candidate acceptance gate (uh2wkj P0-1)
    acc = validate_candidate_acceptance_at_ref(repo_root, gid, c_sha, base_ref=m_sha)
    if not acc.get("ok"):
        return {
            "ok": False,
            "code": acc.get("code") or "CANDIDATE_ACCEPTANCE_FAILED",
            "errors": acc.get("errors") or [],
            "message": "; ".join(acc.get("errors") or ["Candidate acceptance validation failed"]),
        }
    c_coord = _read_json_at_ref(repo_root, c_sha, ".agents/coordination.json") or {}
    c_product_digest = acc["product_tree_digest"]
    evidence_digest = acc["evidence_digest"]

    # Build projection tree using an isolated temporary GIT_INDEX_FILE (zero worktree mutation)
    m_archives = _list_tree_entries(repo_root, m_sha, ".agents/archive")
    c_archives = _list_tree_entries(repo_root, c_sha, ".agents/archive")
    if c_archives != m_archives:
        extra_arch = sorted(k for k in c_archives if c_archives[k] != m_archives.get(k))
        missing_arch = sorted(k for k in m_archives if k not in c_archives)
        return {
            "ok": False,
            "code": "PROJECTION_UNEXPECTED_SOURCE_ARCHIVE",
            "errors": [
                f"PROJECTION_UNEXPECTED_SOURCE_ARCHIVE: candidate C mutated .agents/archive relative to base M (changed={extra_arch[:5]}, missing={missing_arch[:5]})"
            ],
            "message": "Candidate C contains unauthorized .agents/archive changes relative to base M",
        }
    c_goal_entries = _list_tree_entries(repo_root, c_sha, f".agents/goals/{gid}")
    c_all_entries = _list_tree_entries(repo_root, c_sha)

    m_coord = _read_json_at_ref(repo_root, m_sha, ".agents/coordination.json") or {}
    next_fencing = max(
        int(m_coord.get("fencing_token") or 1),
        int(c_coord.get("fencing_token") or 1),
    )
    neutral_coord = build_neutral_coordination_payload(
        fencing_token=next_fencing,
        max_concurrency=int(m_coord.get("max_concurrency") or c_coord.get("max_concurrency") or 1),
    )
    neutral_blob = _hash_object_blob(
        repo_root, (json.dumps(neutral_coord, indent=2, sort_keys=True) + "\n").encode("utf-8")
    )

    with tempfile.TemporaryDirectory(prefix="forge-proj-") as tmpdir:
        idx_path = str(Path(tmpdir) / "index")
        idx_env = {"GIT_INDEX_FILE": idx_path}

        rt = _git(repo_root, "read-tree", c_sha, env=idx_env)
        if rt.returncode != 0:
            return {"ok": False, "code": "READ_TREE_FAILED", "message": rt.stderr.decode("utf-8", errors="replace")}

        # Strip ONLY explicit branch-mutable paths
        to_remove = [p for p in c_all_entries if is_branch_mutable_path(p)]
        if to_remove:
            rm_p = _git(repo_root, "update-index", "--force-remove", "--stdin", env=idx_env, input_bytes=("\n".join(to_remove) + "\n").encode("utf-8"))
            if rm_p.returncode != 0:
                return {"ok": False, "code": "INDEX_REMOVE_FAILED", "message": rm_p.stderr.decode("utf-8", errors="replace")}

        # Write neutral coordination.json
        ui_lines: list[str] = [f"100644 {neutral_blob}\t.agents/coordination.json"]

        # Preserve every archive file from M (never lose another Goal's archive)
        for rel, (mode, blob_sha) in sorted(m_archives.items()):
            ui_lines.append(f"{mode} {blob_sha}\t{rel}")

        # Archive target goal_id from C into .agents/archive/<goal_id>/
        if archive_on_projection:
            goal_prefix = f".agents/goals/{gid}/"
            for rel, (mode, blob_sha) in sorted(c_goal_entries.items()):
                if rel.startswith(goal_prefix):
                    arch_rel = f".agents/archive/{gid}/{rel[len(goal_prefix):]}"
                    ui_lines.append(f"{mode} {blob_sha}\t{arch_rel}")

        upd_p = _git(
            repo_root,
            "update-index",
            "--index-info",
            env=idx_env,
            input_bytes=("\n".join(ui_lines) + "\n").encode("utf-8"),
        )
        if upd_p.returncode != 0:
            return {"ok": False, "code": "INDEX_UPDATE_FAILED", "message": upd_p.stderr.decode("utf-8", errors="replace")}

        wt_p = _git(repo_root, "write-tree", env=idx_env)
        if wt_p.returncode != 0:
            return {"ok": False, "code": "WRITE_TREE_FAILED", "message": wt_p.stderr.decode("utf-8", errors="replace")}
        proj_tree = wt_p.stdout.decode("utf-8").strip()

    src_br = source_branch or _current_branch_name(repo_root) or f"dev/goal/{gid}"
    commit_msg = (
        f"forge: deliver goal {gid} via trusted projection\n\n"
        f"{PROJECTION_TRAILER_HEADER}: {PROJECTION_VERSION}\n"
        f"Forge-Goal-Id: {gid}\n"
        f"Forge-Source-Branch: {src_br}\n"
        f"Forge-Base-Sha: {m_sha}\n"
        f"Forge-Candidate-Sha: {c_sha}\n"
        f"Forge-Product-Tree-Digest: {c_product_digest}\n"
        f"Forge-Evidence-Digest: {evidence_digest}\n"
        f"Forge-Projection-Tree: {proj_tree}\n"
    )
    ct_p = _git(
        repo_root,
        "commit-tree",
        proj_tree,
        "-p",
        m_sha,
        "-p",
        c_sha,
        input_bytes=commit_msg.encode("utf-8"),
    )
    if ct_p.returncode != 0:
        return {"ok": False, "code": "COMMIT_TREE_FAILED", "message": ct_p.stderr.decode("utf-8", errors="replace")}
    proj_sha = ct_p.stdout.decode("utf-8").strip()

    # Self-verify product tree equality immediately
    p_product_digest = compute_product_tree_digest(repo_root, proj_sha)
    if p_product_digest != c_product_digest:
        return {
            "ok": False,
            "code": "PROJECTION_PRODUCT_DRIFT",
            "expected": c_product_digest,
            "actual": p_product_digest,
            "message": "Internal invariant violation: projection product tree diverged from candidate C",
        }

    if projection_branch:
        _git_text(repo_root, "update-ref", f"refs/heads/{projection_branch}", proj_sha)

    return {
        "ok": True,
        "goal_id": gid,
        "projection_sha": proj_sha,
        "base_sha": m_sha,
        "candidate_sha": c_sha,
        "source_branch": src_br,
        "projection_tree": proj_tree,
        "product_tree_digest": c_product_digest,
        "evidence_digest": evidence_digest,
        "archived_goal": archive_on_projection,
    }


def verify_delivery_projection(
    repo_root: Path,
    projection_ref: str,
    *,
    expected_base_ref: str = "",
    expected_goal_id: str = "",
) -> dict[str, Any]:
    """Audit a Forge trusted delivery projection commit `P` against `(M, C)` invariants."""
    errors: list[str] = []
    p_sha = _rev_parse(repo_root, projection_ref)
    if not p_sha:
        return {"ok": False, "errors": [f"PROJECTION_NOT_FOUND: {projection_ref}"]}

    msg_p = _git_text(repo_root, "show", "-s", "--format=%B", p_sha)
    trailers = parse_projection_trailers(msg_p.stdout)
    if trailers.get(PROJECTION_TRAILER_HEADER) != PROJECTION_VERSION:
        return {"ok": False, "errors": ["NOT_A_DELIVERY_PROJECTION"]}

    gid = trailers.get("Forge-Goal-Id", "")
    m_sha = trailers.get("Forge-Base-Sha", "")
    c_sha = trailers.get("Forge-Candidate-Sha", "")
    declared_product_digest = trailers.get("Forge-Product-Tree-Digest", "")
    declared_evidence_digest = trailers.get("Forge-Evidence-Digest", "")

    if expected_goal_id and gid != expected_goal_id:
        errors.append(f"PROJECTION_GOAL_MISMATCH: expected {expected_goal_id}, got {gid}")

    # Verify exact 2-parent merge DAG [M, C]
    parents_p = _git_text(repo_root, "rev-list", "--parents", "-n", "1", p_sha)
    parts = parents_p.stdout.strip().split()
    actual_parents = parts[1:] if len(parts) > 1 else []
    if len(actual_parents) != 2 or actual_parents[0] != m_sha or actual_parents[1] != c_sha:
        errors.append(f"PROJECTION_PARENTS_MISMATCH: actual={actual_parents}, expected=[{m_sha}, {c_sha}]")

    if expected_base_ref:
        exp_m = _rev_parse(repo_root, expected_base_ref)
        if exp_m and exp_m != m_sha:
            errors.append(f"PROJECTION_BASE_MISMATCH: expected {exp_m}, got {m_sha}")

    if not _is_ancestor(repo_root, m_sha, c_sha):
        errors.append("PROJECTION_BASE_NOT_ANCESTOR_OF_CANDIDATE")

    # Verify product tree equality P == C == trailer
    c_digest = compute_product_tree_digest(repo_root, c_sha)
    p_digest = compute_product_tree_digest(repo_root, p_sha)
    if p_digest != c_digest or (declared_product_digest and p_digest != declared_product_digest):
        errors.append(
            f"PROJECTION_PRODUCT_TREE_MISMATCH: P={p_digest[:12]} C={c_digest[:12]} trailer={declared_product_digest[:12]}"
        )

    # Verify zero branch-mutable live Goal state leaked into P
    p_goals_entries = _list_tree_entries(repo_root, p_sha, ".agents/goals")
    if p_goals_entries:
        errors.append(f"PROJECTION_LEAKED_LIVE_GOALS: {sorted(p_goals_entries.keys())[:5]}")
    p_coord = _read_json_at_ref(repo_root, p_sha, ".agents/coordination.json")
    if not isinstance(p_coord, dict):
        errors.append("PROJECTION_MISSING_NEUTRAL_COORDINATION")
    else:
        live_goals = [
            g for g, e in _coord_goals_map(p_coord).items()
            if isinstance(e, dict) and str(e.get("status") or "").upper() in {"ACTIVE", "ACCEPTED", "COMPLETED", "PAUSED"}
        ]
        if live_goals:
            errors.append(f"PROJECTION_NON_NEUTRAL_COORDINATION_GOALS: {live_goals}")
        live_leases = [
            lid for lid, le in (p_coord.get("leases") or {}).items()
            if _is_active_lease(le)
        ]
        if live_leases:
            errors.append(f"PROJECTION_NON_NEUTRAL_LEASES: {live_leases}")

    # Verify zero archive loss relative to M AND strict provenance of any newly added archives
    m_archives = _list_tree_entries(repo_root, m_sha, ".agents/archive")
    p_archives = _list_tree_entries(repo_root, p_sha, ".agents/archive")
    for rel, expected_val in m_archives.items():
        if p_archives.get(rel) != expected_val:
            errors.append(f"PROJECTION_ARCHIVE_LOST_OR_MODIFIED: {rel}")
    added_arch = sorted(rel for rel in p_archives if rel not in m_archives)
    if added_arch and gid:
        expected_prefix = f".agents/archive/{gid}/"
        for rel in added_arch:
            if not rel.startswith(expected_prefix):
                errors.append(f"PROJECTION_FOREIGN_ARCHIVE_ADDED: {rel} outside {expected_prefix}")
        goal_prefix = f".agents/goals/{gid}/"
        c_goal_entries = _list_tree_entries(repo_root, c_sha, f".agents/goals/{gid}")
        expected_goal_arch = {
            f".agents/archive/{gid}/{rel[len(goal_prefix):]}": val
            for rel, val in c_goal_entries.items()
            if rel.startswith(goal_prefix)
        }
        actual_added_goal_arch = {rel: p_archives[rel] for rel in added_arch if rel.startswith(expected_prefix)}
        if actual_added_goal_arch != expected_goal_arch:
            mismatched = sorted(
                k for k in set(actual_added_goal_arch) | set(expected_goal_arch)
                if actual_added_goal_arch.get(k) != expected_goal_arch.get(k)
            )
            errors.append(f"PROJECTION_ARCHIVE_CONTENT_MISMATCH: {mismatched[:5]}")
    elif added_arch and not gid:
        errors.append("PROJECTION_FOREIGN_ARCHIVE_ADDED: archive files added without Forge-Goal-Id")

    # Full authoritative source-candidate acceptance verification on C (never trust trailer/top-level PASS alone)
    if not gid:
        errors.append("PROJECTION_MISSING_GOAL_ID")
    else:
        acc_v = validate_candidate_acceptance_at_ref(repo_root, gid, c_sha, base_ref=m_sha)
        if not acc_v.get("ok"):
            errors.extend(acc_v.get("errors") or ["PROJECTION_CANDIDATE_ACCEPTANCE_FAILED"])
        elif declared_evidence_digest and acc_v.get("evidence_digest") != declared_evidence_digest:
            errors.append("PROJECTION_EVIDENCE_DIGEST_MISMATCH")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "goal_id": gid,
        "projection_sha": p_sha,
        "base_sha": m_sha,
        "candidate_sha": c_sha,
        "product_tree_digest": p_digest,
    }


def sync_goal_branch_with_main(
    repo_root: Path,
    goal_id: str,
    *,
    main_ref: str = "origin/main",
    remote: str = "origin",
) -> dict[str, Any]:
    """Deterministically sync an active Goal worktree branch with latest `main`, preserving branch state.

    - Never hides product/code/config conflicts with `-X ours`/`-X theirs`.
    - Automatically resolves `.agents/coordination.json` in favor of the branch's live state.
    - Invalidates stale `RELEASE.json` when the product/dependency tree changed; preserves
      deterministic equivalence when `main` only added archives / non-product changes.
    """
    gid = str(goal_id or "").strip()
    cur_branch = _current_branch_name(repo_root)
    if not cur_branch:
        return {"ok": False, "code": "DETACHED_HEAD_FORBIDDEN", "message": "Cannot sync from detached HEAD"}

    status_p = _git_text(repo_root, "status", "--porcelain")
    if status_p.stdout.strip():
        return {"ok": False, "code": "WORKTREE_DIRTY", "message": "Commit or clean working tree before syncing with main"}

    if remote and _remote_exists(repo_root, remote):
        base_name = main_ref.split("/", 1)[1] if main_ref.startswith(f"{remote}/") else main_ref
        _git_text(repo_root, "fetch", "--no-tags", remote, base_name)

    old_head = _rev_parse(repo_root, "HEAD")
    target_main = _rev_parse(repo_root, main_ref)
    if not old_head or not target_main:
        return {"ok": False, "code": "REF_NOT_FOUND", "message": f"Cannot resolve HEAD or {main_ref!r}"}

    old_product_digest = compute_product_tree_digest(repo_root, old_head)
    if _is_ancestor(repo_root, target_main, old_head):
        return {
            "ok": True,
            "goal_id": gid,
            "branch": cur_branch,
            "already_up_to_date": True,
            "old_head": old_head,
            "new_head": old_head,
            "main_sha": target_main,
            "product_changed": False,
            "revalidation_required": False,
            "old_product_digest": old_product_digest,
            "new_product_digest": old_product_digest,
        }

    # Snapshot branch live coordination.json and active goal directory before merge
    branch_coord_bytes = _read_blob_at_ref(repo_root, old_head, ".agents/coordination.json")
    branch_goal_entries = _list_tree_entries(repo_root, old_head, f".agents/goals/{gid}")

    merge_p = _git_text(repo_root, "merge", "--no-commit", "--no-ff", target_main)

    # Restore branch's live coordination.json so neutral main never wipes active branch state
    if branch_coord_bytes is not None:
        coord_path = repo_root / ".agents/coordination.json"
        coord_path.parent.mkdir(parents=True, exist_ok=True)
        coord_path.write_bytes(branch_coord_bytes)
        _git_text(repo_root, "add", ".agents/coordination.json")

    # Restore branch's active goal files if merge touched them (e.g. if main didn't have them)
    for rel, (_, blob_sha) in branch_goal_entries.items():
        dst = repo_root / rel
        if not dst.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            blob = _git(repo_root, "cat-file", "blob", blob_sha)
            if blob.returncode == 0:
                dst.write_bytes(blob.stdout)
                _git_text(repo_root, "add", rel)

    # Check if any real product/config/code conflicts remain
    unmerged_p = _git_text(repo_root, "diff", "--name-only", "--diff-filter=U")
    conflicted = [line.strip() for line in unmerged_p.stdout.splitlines() if line.strip()]
    if conflicted or (merge_p.returncode != 0 and not (repo_root / ".git/MERGE_HEAD").exists()):
        _git_text(repo_root, "merge", "--abort")
        return {
            "ok": False,
            "code": "SYNC_CONFLICT",
            "goal_id": gid,
            "branch": cur_branch,
            "main_sha": target_main,
            "conflicted_files": conflicted,
            "message": f"Real conflict while syncing {cur_branch} with {main_ref}: {conflicted}",
        }

    commit_p = _git_text(
        repo_root,
        "commit",
        "--no-edit",
        "-m",
        f"forge: sync {gid} with main {target_main[:12]}",
    )
    if commit_p.returncode != 0:
        _git_text(repo_root, "merge", "--abort")
        return {
            "ok": False,
            "code": "SYNC_COMMIT_FAILED",
            "message": commit_p.stderr.strip() or commit_p.stdout.strip(),
        }

    new_head = _rev_parse(repo_root, "HEAD") or old_head
    new_product_digest = compute_product_tree_digest(repo_root, new_head)
    product_changed = new_product_digest != old_product_digest
    revalidation_required = product_changed

    # If product/dependency tree changed, invalidate stale RELEASE.json on branch so stale PASS cannot ship
    invalidated_release = False
    rel_path = repo_root / f".agents/goals/{gid}/RELEASE.json"
    if product_changed and rel_path.is_file():
        try:
            rel_obj = json.loads(rel_path.read_text(encoding="utf-8"))
            if isinstance(rel_obj, dict) and str(rel_obj.get("verdict") or "").upper() == "PASS":
                rel_obj["verdict"] = "STALE_AFTER_MAIN_SYNC"
                rel_obj["invalidated_by_main_sha"] = target_main
                rel_obj["invalidated_at"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")
                rel_path.write_text(json.dumps(rel_obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")
                _git_text(repo_root, "add", str(rel_path.relative_to(repo_root)))
                _git_text(repo_root, "commit", "-m", f"forge: invalidate stale candidate release after main sync {target_main[:12]}")
                new_head = _rev_parse(repo_root, "HEAD") or new_head
                invalidated_release = True
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "ok": True,
        "goal_id": gid,
        "branch": cur_branch,
        "already_up_to_date": False,
        "old_head": old_head,
        "new_head": new_head,
        "main_sha": target_main,
        "product_changed": product_changed,
        "revalidation_required": revalidation_required,
        "invalidated_release": invalidated_release,
        "old_product_digest": old_product_digest,
        "new_product_digest": new_product_digest,
    }


def conditional_land_projection(
    repo_root: Path,
    projection_ref: str,
    *,
    target_branch: str = "main",
    expected_base_sha: str,
    remote: str = "origin",
) -> dict[str, Any]:
    """Land a verified delivery projection `P` onto `target_branch` via strict CAS (fails closed on stale base)."""
    v = verify_delivery_projection(repo_root, projection_ref)
    if not v["ok"]:
        return {"ok": False, "code": "INVALID_DELIVERY_PROJECTION", "errors": v["errors"]}

    p_sha = v["projection_sha"]
    if v["base_sha"] != expected_base_sha:
        return {
            "ok": False,
            "code": "BASE_SHA_MISMATCH",
            "expected_base_sha": expected_base_sha,
            "projection_base_sha": v["base_sha"],
            "message": "Projection first parent M does not match expected_base_sha",
        }

    use_remote = bool(remote and _remote_exists(repo_root, remote))
    if use_remote:
        actual_remote = _ls_remote_head(repo_root, remote, target_branch)
        if actual_remote != expected_base_sha:
            return {
                "ok": False,
                "code": "STALE_MAIN_BASE",
                "target_branch": target_branch,
                "expected_base_sha": expected_base_sha,
                "actual_remote_sha": actual_remote,
                "message": f"Remote {target_branch} moved from {expected_base_sha[:12]} to {(actual_remote or 'missing')[:12]}; re-sync and revalidate required.",
            }
        # Strict atomic expected-base fast-forward CAS (cannot accept if remote moved to another ancestor of P)
        if not _is_ancestor(repo_root, expected_base_sha, p_sha):
            return {
                "ok": False,
                "code": "PROJECTION_NOT_FAST_FORWARD",
                "target_branch": target_branch,
                "expected_base_sha": expected_base_sha,
                "message": "Projection commit is not a fast-forward descendant of expected_base_sha",
            }
        push_p = _git_text(
            repo_root,
            "push",
            f"--force-with-lease=refs/heads/{target_branch}:{expected_base_sha}",
            remote,
            f"{p_sha}:refs/heads/{target_branch}",
        )
        if push_p.returncode != 0:
            return {
                "ok": False,
                "code": "STALE_MAIN_BASE",
                "target_branch": target_branch,
                "message": push_p.stderr.strip() or push_p.stdout.strip(),
            }
        # Update local tracking ref cleanly
        _git_text(repo_root, "fetch", "--no-tags", remote, target_branch)
    else:
        upd = _git_text(repo_root, "update-ref", f"refs/heads/{target_branch}", p_sha, expected_base_sha)
        if upd.returncode != 0:
            return {
                "ok": False,
                "code": "STALE_MAIN_BASE",
                "target_branch": target_branch,
                "message": upd.stderr.strip() or "Local target branch moved concurrently",
            }

    return {
        "ok": True,
        "goal_id": v["goal_id"],
        "target_branch": target_branch,
        "old_base_sha": expected_base_sha,
        "new_main_sha": p_sha,
        "product_tree_digest": v["product_tree_digest"],
    }


def archive_goal_to_main(
    repo_root: Path,
    goal_id: str,
    *,
    source_ref: str = "HEAD",
    target_branch: str = "main",
    expected_base_sha: str = "",
    remote: str = "origin",
) -> dict[str, Any]:
    """Idempotent archive-only follow-up sync onto `target_branch` preserving exact product tree equality."""
    gid = str(goal_id or "").strip()
    if not validate_goal_id_segment(gid):
        return {"ok": False, "code": "INVALID_GOAL_ID", "message": f"Invalid goal_id: {gid!r}"}

    use_remote = bool(remote and _remote_exists(repo_root, remote))
    if use_remote:
        _git_text(repo_root, "fetch", "--no-tags", remote, target_branch)
        main_sha = _rev_parse(repo_root, f"refs/remotes/{remote}/{target_branch}") or _rev_parse(
            repo_root, f"refs/heads/{target_branch}"
        )
    else:
        main_sha = _rev_parse(repo_root, f"refs/heads/{target_branch}")

    if not main_sha:
        return {"ok": False, "code": "BASE_BRANCH_NOT_FOUND", "message": f"Target branch {target_branch!r} not found"}
    if expected_base_sha and main_sha != expected_base_sha:
        return {
            "ok": False,
            "code": "STALE_MAIN_BASE",
            "expected_base_sha": expected_base_sha,
            "actual_main_sha": main_sha,
        }

    c_sha = _rev_parse(repo_root, source_ref)
    if not c_sha:
        return {"ok": False, "code": "SOURCE_REF_NOT_FOUND", "message": f"Cannot resolve {source_ref!r}"}

    c_goal_entries = _list_tree_entries(repo_root, c_sha, f".agents/goals/{gid}")
    if not c_goal_entries:
        return {"ok": False, "code": "GOAL_DIR_MISSING", "message": f"No .agents/goals/{gid} in {source_ref}"}

    # Refuse archiving undelivered or failing sources (must already be ancestor of main_sha)
    if not _is_ancestor(repo_root, c_sha, main_sha):
        return {
            "ok": False,
            "code": "ARCHIVE_SOURCE_NOT_DELIVERED",
            "source_sha": c_sha,
            "main_sha": main_sha,
            "message": f"Refusing to archive undelivered source {c_sha[:12]} (not an ancestor of {target_branch!r} {main_sha[:12]})",
        }
    acc_arch = validate_candidate_acceptance_at_ref(repo_root, gid, c_sha)
    if not acc_arch.get("ok"):
        return {
            "ok": False,
            "code": acc_arch.get("code") or "ARCHIVE_SOURCE_NOT_ACCEPTED",
            "errors": acc_arch.get("errors") or [],
            "message": f"Refusing to archive unverified source for Goal {gid!r}",
        }

    goal_prefix = f".agents/goals/{gid}/"
    desired_archive = {
        f".agents/archive/{gid}/{rel[len(goal_prefix):]}": val
        for rel, val in c_goal_entries.items()
        if rel.startswith(goal_prefix)
    }
    existing_archive = _list_tree_entries(repo_root, main_sha, f".agents/archive/{gid}")
    if existing_archive == desired_archive:
        return {
            "ok": True,
            "goal_id": gid,
            "idempotent_noop": True,
            "target_branch": target_branch,
            "main_sha": main_sha,
        }
    for rel, ex_val in existing_archive.items():
        if desired_archive.get(rel) != ex_val:
            return {
                "ok": False,
                "code": "ARCHIVE_ALREADY_EXISTS_CONFLICT",
                "conflicting_file": rel,
                "message": f"Refusing to overwrite or delete existing read-only archive file {rel!r}",
            }

    # Build archive-only commit on main_sha with ZERO product tree change
    with tempfile.TemporaryDirectory(prefix="forge-arch-") as tmpdir:
        idx_path = str(Path(tmpdir) / "index")
        idx_env = {"GIT_INDEX_FILE": idx_path}
        _git(repo_root, "read-tree", main_sha, env=idx_env)
        ui_lines = [f"{mode} {blob_sha}\t{rel}" for rel, (mode, blob_sha) in sorted(desired_archive.items())]
        _git(repo_root, "update-index", "--index-info", env=idx_env, input_bytes=("\n".join(ui_lines) + "\n").encode("utf-8"))
        tree_sha = _git(repo_root, "write-tree", env=idx_env).stdout.decode("utf-8").strip()

    msg = f"forge: archive goal {gid} (archive-only sync)\n\nForge-Archive-Only: v1\nForge-Goal-Id: {gid}\nForge-Source-Candidate: {c_sha}\n"
    new_sha = _git(repo_root, "commit-tree", tree_sha, "-p", main_sha, input_bytes=msg.encode("utf-8")).stdout.decode("utf-8").strip()

    if compute_product_tree_digest(repo_root, new_sha) != compute_product_tree_digest(repo_root, main_sha):
        return {"ok": False, "code": "ARCHIVE_PRODUCT_DRIFT", "message": "Archive-only commit mutated product tree"}

    if use_remote:
        push_p = _git_text(repo_root, "push", remote, f"{new_sha}:refs/heads/{target_branch}")
        if push_p.returncode != 0:
            return {"ok": False, "code": "STALE_MAIN_BASE", "message": push_p.stderr.strip()}
        _git_text(repo_root, "fetch", "--no-tags", remote, target_branch)
    else:
        upd = _git_text(repo_root, "update-ref", f"refs/heads/{target_branch}", new_sha, main_sha)
        if upd.returncode != 0:
            return {"ok": False, "code": "STALE_MAIN_BASE", "message": upd.stderr.strip()}

    return {
        "ok": True,
        "goal_id": gid,
        "idempotent_noop": False,
        "target_branch": target_branch,
        "old_main_sha": main_sha,
        "new_main_sha": new_sha,
    }


def cleanup_goal_branch(
    repo_root: Path,
    goal_id: str,
    *,
    base_branch: str = "main",
    remote: str = "origin",
    expected_remote_sha: str = "",
    worktree_path: Path | None = None,
    branch_prefix: str = "dev/goal/",
    projection_ref: str | None = None,
    allow_legacy_non_projection: bool = False,
) -> dict[str, Any]:
    """Guarded cleanup of an on-demand Goal branch.

    Refuses deletion if:
    - Target worktree has uncommitted changes (`WORKTREE_DIRTY`)
    - Goal is `PAUSED` (`GOAL_PAUSED`)
    - Branch holds active leases (`ACTIVE_LEASES_PRESENT`)
    - Goal is not archived/delivered on `base_branch` (`GOAL_UNDELIVERED` / `ARCHIVE_MISSING`)
    - Post-merge `verify_landed_delivery` fails (enforced by default and whenever a projection ref exists)
    - Remote branch ref drifted past verified SHA (`REMOTE_REF_DRIFTED`)
    """
    gid = str(goal_id or "").strip()
    if not validate_goal_id_segment(gid):
        return {"ok": False, "code": "INVALID_GOAL_ID", "message": f"Invalid goal_id: {gid!r}"}

    branch = f"{branch_prefix}{gid}"
    use_remote = bool(remote and _remote_exists(repo_root, remote))

    # 1. Check worktree cleanliness if provided
    if worktree_path is not None and Path(worktree_path).exists():
        st = _git_text(Path(worktree_path), "status", "--porcelain")
        if st.stdout.strip():
            return {"ok": False, "code": "WORKTREE_DIRTY", "branch": branch, "message": "Worktree has uncommitted changes"}

    local_sha = _rev_parse(repo_root, f"refs/heads/{branch}")
    remote_sha = _ls_remote_head(repo_root, remote, branch) if use_remote else None
    inspect_sha = local_sha or remote_sha
    if not inspect_sha:
        return {"ok": False, "code": "BRANCH_NOT_FOUND", "branch": branch, "message": f"Branch {branch!r} does not exist"}

    if use_remote and remote_sha:
        if expected_remote_sha and remote_sha != expected_remote_sha:
            return {
                "ok": False,
                "code": "REMOTE_REF_DRIFTED",
                "branch": branch,
                "expected_remote_sha": expected_remote_sha,
                "actual_remote_sha": remote_sha,
                "message": "Remote branch ref moved past verified SHA",
            }
        if local_sha and remote_sha != local_sha:
            return {
                "ok": False,
                "code": "REMOTE_REF_DRIFTED",
                "branch": branch,
                "local_sha": local_sha,
                "actual_remote_sha": remote_sha,
                "message": "Remote branch ref differs from local branch tip",
            }

    # 2. Check branch coordination state (refuse if PAUSED or active leases)
    b_coord = _read_json_at_ref(repo_root, inspect_sha, ".agents/coordination.json")
    if isinstance(b_coord, dict):
        g_entry = _coord_goals_map(b_coord).get(gid)
        if isinstance(g_entry, dict) and str(g_entry.get("status") or "").upper() == "PAUSED":
            return {"ok": False, "code": "GOAL_PAUSED", "branch": branch, "message": f"Refusing to delete PAUSED Goal branch {branch!r}"}
        active_leases = [
            lid for lid, le in (b_coord.get("leases") or {}).items()
            if _is_active_lease(le)
        ]
        if active_leases:
            return {
                "ok": False,
                "code": "ACTIVE_LEASES_PRESENT",
                "branch": branch,
                "active_leases": active_leases,
                "message": f"Refusing to delete branch with active lease(s): {active_leases}",
            }

    # 3. Verify Goal is delivered AND archived on base_branch
    target_base_ref = f"refs/heads/{base_branch}"
    if use_remote:
        _git_text(repo_root, "fetch", "--no-tags", remote, base_branch)
        remote_base_ref = f"refs/remotes/{remote}/{base_branch}"
        if _rev_parse(repo_root, remote_base_ref):
            target_base_ref = remote_base_ref
        main_sha = _rev_parse(repo_root, remote_base_ref) or _rev_parse(
            repo_root, f"refs/heads/{base_branch}"
        )
    else:
        main_sha = _rev_parse(repo_root, f"refs/heads/{base_branch}")

    if not main_sha:
        return {"ok": False, "code": "BASE_BRANCH_NOT_FOUND", "message": f"Base branch {base_branch!r} not found"}

    main_archive = _list_tree_entries(repo_root, main_sha, f".agents/archive/{gid}")
    if not main_archive or f".agents/archive/{gid}/RELEASE.json" not in main_archive:
        return {
            "ok": False,
            "code": "ARCHIVE_MISSING",
            "branch": branch,
            "message": f"Goal {gid!r} is not archived with RELEASE.json on {base_branch!r}; refusing cleanup",
        }

    if not _is_ancestor(repo_root, inspect_sha, main_sha):
        return {
            "ok": False,
            "code": "GOAL_UNDELIVERED",
            "branch": branch,
            "branch_sha": inspect_sha,
            "main_sha": main_sha,
            "message": f"Branch tip {inspect_sha[:12]} is not an ancestor of {base_branch!r} ({main_sha[:12]})",
        }

    # 3b. Enforce verify_landed_delivery before deleting any branch or worktree.
    effective_proj_ref = str(projection_ref or "").strip()
    has_proj_ref = bool(
        effective_proj_ref
        or _rev_parse(repo_root, f"refs/heads/forge/deliver/{gid}")
        or (use_remote and _rev_parse(repo_root, f"refs/remotes/{remote}/forge/deliver/{gid}"))
    )
    if (not allow_legacy_non_projection) or has_proj_ref:
        landed = verify_landed_delivery(
            repo_root,
            goal_id=gid,
            base_ref=target_base_ref,
            projection_ref=effective_proj_ref,
        )
        if not landed.get("ok"):
            return {
                "ok": False,
                "code": landed.get("code") or "LANDED_DELIVERY_UNVERIFIED",
                "branch": branch,
                "goal_id": gid,
                "base_ref": target_base_ref,
                "errors": landed.get("errors") or [],
                "message": landed.get("message") or "verify-landed-delivery failed; refusing cleanup",
            }

    # 4. Safe cleanup: remove worktree first if requested, then delete local & remote branch via CAS
    wt_removed = False
    if worktree_path is not None and Path(worktree_path).exists():
        rm_wt = _git_text(repo_root, "worktree", "remove", str(Path(worktree_path).resolve()))
        if rm_wt.returncode != 0:
            return {"ok": False, "code": "WORKTREE_REMOVE_FAILED", "message": rm_wt.stderr.strip()}
        wt_removed = True

    deleted_local = False
    if local_sha:
        cur_br = _current_branch_name(repo_root)
        if cur_br == branch:
            return {
                "ok": False,
                "code": "BRANCH_CURRENTLY_CHECKED_OUT",
                "branch": branch,
                "message": f"Cannot delete currently checked-out branch {branch!r}",
            }
        del_p = _git_text(repo_root, "branch", "-D", branch)
        if del_p.returncode != 0:
            return {"ok": False, "code": "LOCAL_BRANCH_DELETE_FAILED", "message": del_p.stderr.strip()}
        deleted_local = True

    deleted_remote = False
    if use_remote and remote_sha:
        del_r = _git_text(
            repo_root,
            "push",
            f"--force-with-lease=refs/heads/{branch}:{remote_sha}",
            remote,
            f":refs/heads/{branch}",
        )
        if del_r.returncode != 0:
            return {"ok": False, "code": "REMOTE_BRANCH_DELETE_FAILED", "message": del_r.stderr.strip()}
        deleted_remote = True

    return {
        "ok": True,
        "goal_id": gid,
        "branch": branch,
        "deleted_local": deleted_local,
        "deleted_remote": deleted_remote,
        "worktree_removed": wt_removed,
    }


def check_default_branch_neutral(
    repo_root: Path,
    ref: str = "HEAD",
) -> dict[str, Any]:
    """Fail closed if a default-branch candidate tree contains live/active/paused/accepted/completed Goal state.

    Permits ordinary non-Goal changes (`src/`, `docs/`, etc.), existing `.agents/archive/**`,
    neutral `.agents/coordination.json`, or absent `.agents/coordination.json`.
    """
    resolved = _rev_parse(repo_root, ref)
    if not resolved:
        return {
            "ok": False,
            "code": "REF_NOT_FOUND",
            "ref": ref,
            "errors": [f"REF_NOT_FOUND: cannot resolve {ref!r}"],
        }

    errors: list[str] = []
    entries = _list_tree_entries(repo_root, resolved)

    live_goals = sorted(p for p in entries if p.startswith(".agents/goals/"))
    if live_goals:
        errors.append(
            f"MAIN_CONTAINS_LIVE_GOALS: {len(live_goals)} file(s) under .agents/goals/ (e.g. {live_goals[:3]})"
        )

    legacy_current = sorted(p for p in entries if p.startswith(".agents/current/"))
    if legacy_current:
        errors.append(
            f"MAIN_CONTAINS_LEGACY_CURRENT: {len(legacy_current)} file(s) under .agents/current/ (e.g. {legacy_current[:3]})"
        )

    if ".agents/coordination.json" in entries:
        raw_coord = _read_blob_at_ref(repo_root, resolved, ".agents/coordination.json")
        try:
            coord = json.loads(raw_coord.decode("utf-8")) if raw_coord is not None else None
        except (UnicodeDecodeError, json.JSONDecodeError):
            coord = None
        if not isinstance(coord, dict):
            errors.append("INVALID_COORDINATION_JSON: .agents/coordination.json is not a valid JSON object")
        else:
            goals = _coord_goals_map(coord)
            non_neutral_goals = sorted(
                (str(gid), str(entry.get("status") or "").strip().upper())
                for gid, entry in goals.items()
                if isinstance(entry, dict)
                and str(entry.get("status") or "").strip().upper() in {"ACTIVE", "PAUSED", "ACCEPTED", "COMPLETED"}
            )
            if non_neutral_goals:
                errors.append(
                    f"MAIN_NON_NEUTRAL_COORDINATION_GOALS: {non_neutral_goals}"
                )
            leases = coord.get("leases")
            if isinstance(leases, dict):
                active_leases = sorted(str(lid) for lid, le in leases.items() if _is_active_lease(le))
                if active_leases:
                    errors.append(f"MAIN_NON_NEUTRAL_LEASES: {active_leases}")

    return {
        "ok": len(errors) == 0,
        "code": "OK" if not errors else errors[0].split(":", 1)[0],
        "ref": resolved,
        "errors": errors,
    }


def verify_landed_delivery(
    repo_root: Path,
    *,
    goal_id: str,
    base_ref: str = "main",
    projection_ref: str = "",
    candidate_ref: str = "",
) -> dict[str, Any]:
    """Verify post-merge actual default-branch ancestry and neutrality for a landed Goal delivery.

    Rejects squash/rebase merges even when the resulting tree is byte-for-byte identical,
    because they destroy trusted `Forge-Delivery-Projection: v1` and candidate commit ancestry.
    Must pass on actual `main` (or `base_ref`) before declaring trusted delivery complete or
    running `cleanup-goal-branch`.
    """
    gid = str(goal_id or "").strip()
    if not validate_goal_id_segment(gid):
        return {
            "ok": False,
            "code": "INVALID_GOAL_ID",
            "goal_id": gid,
            "message": f"Invalid goal_id segment: {gid!r}",
        }

    base_sha = _rev_parse(repo_root, base_ref)
    if not base_sha:
        return {
            "ok": False,
            "code": "BASE_REF_NOT_FOUND",
            "goal_id": gid,
            "base_ref": base_ref,
            "message": f"Base ref {base_ref!r} not found in repository",
        }

    effective_projection_ref = str(projection_ref or "").strip()
    if not effective_projection_ref:
        for candidate_proj in (
            f"refs/heads/forge/deliver/{gid}",
            f"refs/remotes/origin/forge/deliver/{gid}",
        ):
            if _rev_parse(repo_root, candidate_proj):
                effective_projection_ref = candidate_proj
                break
    if not effective_projection_ref:
        return {
            "ok": False,
            "code": "MISSING_PROJECTION_REF",
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "message": (
                f"No projection ref provided and neither forge/deliver/{gid} nor "
                f"origin/forge/deliver/{gid} exists; refusing to verify landed delivery without projection evidence."
            ),
        }

    projection_sha = _rev_parse(repo_root, effective_projection_ref) or ""
    if not projection_sha:
        return {
            "ok": False,
            "code": "PROJECTION_NOT_FOUND",
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "projection_ref": effective_projection_ref,
            "message": f"Projection ref {effective_projection_ref!r} not found in repository",
        }

    proj_v = verify_delivery_projection(repo_root, projection_sha, expected_goal_id=gid)
    if not proj_v.get("ok"):
        errors = list(proj_v.get("errors") or ["PROJECTION_VERIFICATION_FAILED"])
        code = "PROJECTION_VERIFICATION_FAILED"
        for err in errors:
            candidate_code = str(err).split(":", 1)[0].strip()
            if re.fullmatch(r"[A-Z][A-Z0-9_]+", candidate_code):
                code = candidate_code
                break
        return {
            "ok": False,
            "code": code,
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "projection_sha": projection_sha,
            "errors": errors,
            "message": (
                f"Projection {projection_sha[:12]} failed verify-delivery-projection: "
                f"{'; '.join(errors)}"
            ),
        }

    candidate_sha = str(proj_v.get("candidate_sha") or "").strip()
    if not candidate_sha:
        return {
            "ok": False,
            "code": "CANDIDATE_NOT_FOUND",
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "projection_sha": projection_sha,
            "message": f"Verified projection {projection_sha[:12]} is missing candidate_sha",
        }

    explicit_candidate_ref = str(candidate_ref or "").strip()
    if explicit_candidate_ref:
        resolved_candidate = _rev_parse(repo_root, explicit_candidate_ref) or ""
        if not resolved_candidate:
            return {
                "ok": False,
                "code": "CANDIDATE_NOT_FOUND",
                "goal_id": gid,
                "base_ref": base_ref,
                "base_sha": base_sha,
                "projection_sha": projection_sha,
                "candidate_ref": explicit_candidate_ref,
                "message": f"Candidate ref {explicit_candidate_ref!r} not found in repository",
            }
        if resolved_candidate != candidate_sha:
            return {
                "ok": False,
                "code": "CANDIDATE_MISMATCH",
                "goal_id": gid,
                "base_ref": base_ref,
                "base_sha": base_sha,
                "projection_sha": projection_sha,
                "candidate_sha": candidate_sha,
                "provided_candidate_sha": resolved_candidate,
                "message": (
                    f"Explicit candidate_ref {explicit_candidate_ref!r} ({resolved_candidate[:12]}) "
                    f"does not match verified projection candidate {candidate_sha[:12]}"
                ),
            }

    if not _is_ancestor(repo_root, projection_sha, base_sha):
        return {
            "ok": False,
            "code": "PROJECTION_NOT_ANCESTOR",
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "projection_sha": projection_sha,
            "candidate_sha": candidate_sha,
            "message": (
                f"Projection commit {projection_sha[:12]} is not an ancestor of {base_ref!r} ({base_sha[:12]}). "
                "Squash/rebase merges destroy trusted projection ancestry even when the tree is identical; "
                "this merge MUST NOT be counted as trusted delivery and cleanup-goal-branch MUST NOT run."
            ),
        }

    if not _is_ancestor(repo_root, candidate_sha, base_sha):
        return {
            "ok": False,
            "code": "CANDIDATE_NOT_ANCESTOR",
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "projection_sha": projection_sha,
            "candidate_sha": candidate_sha,
            "message": (
                f"Candidate commit {candidate_sha[:12]} is not an ancestor of {base_ref!r} ({base_sha[:12]}). "
                "Squash/rebase merges destroy trusted projection ancestry even when the tree is identical; "
                "this merge MUST NOT be counted as trusted delivery and cleanup-goal-branch MUST NOT run."
            ),
        }

    rel_path = f".agents/archive/{gid}/RELEASE.json"
    rel_raw = _read_blob_at_ref(repo_root, base_sha, rel_path)
    if rel_raw is None:
        return {
            "ok": False,
            "code": "ARCHIVE_MISSING",
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "projection_sha": projection_sha,
            "candidate_sha": candidate_sha,
            "message": f"Missing archived release receipt {rel_path!r} on {base_ref!r} ({base_sha[:12]})",
        }
    try:
        rel_obj = json.loads(rel_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {
            "ok": False,
            "code": "INVALID_RELEASE_JSON",
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "message": f"Archived {rel_path!r} is not valid JSON",
        }
    if not isinstance(rel_obj, dict):
        return {
            "ok": False,
            "code": "INVALID_RELEASE_JSON",
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "message": f"Archived {rel_path!r} must be a JSON object",
        }
    verdict_errors = release_ops.validate_release_top_verdict(rel_obj)
    if verdict_errors:
        return {
            "ok": False,
            "code": "RELEASE_VERDICT_NOT_PASS",
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "verdict": rel_obj.get("verdict"),
            "errors": verdict_errors,
            "message": f"Archived {rel_path!r} failed top-level PASS verdict check: {'; '.join(verdict_errors)}",
        }

    neutral = check_default_branch_neutral(repo_root, ref=base_sha)
    if not neutral.get("ok"):
        return {
            "ok": False,
            "code": "BASE_NOT_NEUTRAL",
            "goal_id": gid,
            "base_ref": base_ref,
            "base_sha": base_sha,
            "projection_sha": projection_sha,
            "candidate_sha": candidate_sha,
            "errors": neutral.get("errors") or [],
            "message": f"Base ref {base_ref!r} ({base_sha[:12]}) failed default-branch neutrality check",
        }

    tree_p = _git_text(repo_root, "rev-parse", "--verify", f"{base_sha}^{{tree}}")
    tree_sha = tree_p.stdout.strip() if tree_p.returncode == 0 else ""

    return {
        "ok": True,
        "code": "LANDED_VERIFIED",
        "goal_id": gid,
        "base_ref": base_ref,
        "base_sha": base_sha,
        "projection_sha": projection_sha,
        "candidate_sha": candidate_sha,
        "tree_sha": tree_sha,
    }

