"""Release verification, complete-release, bare/gitea integration, v0.5 migration, and coordination CLI commands."""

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


def _f(name: str) -> Any:
    if _PROTO is None:
        raise RuntimeError(f"{__name__} facade not bound before accessing {name}")
    return getattr(_PROTO, name)


def _release_git(repo_root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], cwd=repo_root, capture_output=True)

def _release_record(repo_root: Path, name: str, *, goal_id: str | None = None) -> dict[str, Any]:
    path = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id) / name
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{name}: missing regular file")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError(f"{name}: expected a version 1 JSON object")
    return data

def _release_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())

def _release_artifact(
    repo_root: Path,
    evidence: dict[str, Any],
    *,
    phase: str = "acceptance",
    expected_candidate_sha: str = "",
    expected_run_id: str = "",
    expected_run_attempt: int | None = None,
    expected_env_fingerprint: str = "",
    sealed: bool | None = None,
) -> bool:
    res = coordination.verify_evidence_artifact(
        repo_root,
        evidence,
        phase=phase,
        expected_candidate_sha=expected_candidate_sha,
        expected_run_id=expected_run_id,
        expected_run_attempt=expected_run_attempt,
        expected_env_fingerprint=expected_env_fingerprint,
        sealed=sealed,
    )
    return bool(res.get("ok"))

def _candidate_changes(repo_root: Path, candidate: str, *, goal_id: str | None = None) -> list[str]:
    # Receipt writes and orchestration checkpoints happen after the product commit.
    goal_rel = _PROTO._resolve_goal_rel(repo_root, goal_id=goal_id)
    metadata = {
        ".agents/lock.json",
        coordination.COORDINATION_REL,
        f"{goal_rel}/TASKS.yaml",
        f"{goal_rel}/HANDOFF.md",
        f"{goal_rel}/PROGRESS.jsonl",
        f"{goal_rel}/RELEASE.json",
        f"{goal_rel}/L3-EVIDENCE.md",
    }
    changed: set[str] = set()
    for args in (
        ("diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", candidate, "--"),
        ("diff", "--cached", "--no-ext-diff", "--no-renames", "--name-only", "-z", candidate, "--"),
        ("ls-files", "--others", "--exclude-standard", "-z"),
    ):
        result = _release_git(repo_root, *args)
        if result.returncode:
            raise ValueError("candidate comparison failed")
        changed.update(os.fsdecode(path) for path in result.stdout.split(b"\0") if path)
    return sorted(
        path for path in changed
        if path not in metadata
        and not path.startswith(f"{goal_rel}/evidence/")
        and not path.startswith(".agents/current/evidence/")
    )

_META_TASK_IDS = frozenset({"T000", "T001", "T998", "T999"})

def _obligation_target_ids(obligation_id: str, obligation: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    oid = str(obligation_id or "").strip()
    if oid:
        ids.add(oid)
    refines = str(obligation.get("refines") or "").strip()
    if refines:
        ids.add(refines)
    return ids

def _clause_mapped_tasks(
    task_map: dict[str, dict[str, Any]],
    target_ids: set[str],
) -> list[dict[str, Any]]:
    if not target_ids:
        return []
    mapped: list[dict[str, Any]] = []
    for tid, task in task_map.items():
        if tid in _META_TASK_IDS or not isinstance(task, dict):
            continue
        clauses = {str(c).strip() for c in (task.get("clauses") or []) if str(c).strip()}
        if clauses & target_ids:
            mapped.append(task)
    return mapped

def _read_verify_receipt_cmd(repo_root: Path, rel_path: str) -> str:
    rel = str(rel_path or "").strip()
    if not rel:
        return ""
    fp = repo_root / rel
    if fp.is_symlink() or not fp.is_file():
        return ""
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("verify_cmd") or "").strip()

def _has_non_hygiene_supporting_verify_receipt(
    repo_root: Path,
    obligation_id: str,
    obligation: dict[str, Any],
    result: dict[str, Any],
    *,
    ev_dir: Path,
    task_map: dict[str, dict[str, Any]],
    goal_id: str,
    candidate: str,
) -> bool:
    supporting = result.get("supporting_artifacts")
    if not isinstance(supporting, list) or not ev_dir.is_dir():
        return False
    try:
        ev_dir_resolved = ev_dir.resolve()
    except OSError:
        return False
    target_ids = _obligation_target_ids(obligation_id, obligation)
    mapped_tasks = _clause_mapped_tasks(task_map, target_ids)
    mapped_non_hygiene_cmds = [
        tcmd
        for t in mapped_tasks
        for tcmd in (str(t.get("verify_cmd") or "").strip(),)
        if tcmd and not auto_exec.is_hygiene_or_meta_verify_cmd(tcmd)
    ]
    for item in supporting:
        rel = ""
        if isinstance(item, str):
            rel = item.strip()
        elif isinstance(item, dict):
            rel = str(item.get("artifact") or item.get("path") or "").strip()
        if not rel:
            continue
        fp = repo_root / rel
        if fp.is_symlink() or not fp.is_file():
            continue
        try:
            fp_resolved = fp.resolve()
            if not fp_resolved.is_relative_to(ev_dir_resolved):
                continue
        except (OSError, ValueError):
            continue
        name = fp.name
        if not (name.startswith("verify-") and name.endswith(".json")):
            continue
        sup_tid = fp.stem[len("verify-"):]
        if sup_tid not in task_map:
            continue
        try:
            rdata = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(rdata, dict) or rdata.get("exit_code") != 0:
            continue
        cmd = str(rdata.get("verify_cmd") or "").strip()
        if not cmd or auto_exec.is_hygiene_or_meta_verify_cmd(cmd):
            continue
        sup_clauses = {
            str(c).strip()
            for c in (task_map[sup_tid].get("clauses") or [])
            if str(c).strip()
        }
        if sup_clauses:
            if not (sup_clauses & target_ids):
                continue
        elif mapped_tasks:
            if sup_tid != "T998":
                continue
            if not all(auto_exec.verify_cmd_subsumes(cmd, tcmd) for tcmd in mapped_non_hygiene_cmds):
                continue
        v_errs = _PROTO.validate_verify_receipt(
            repo_root,
            sup_tid,
            task_map[sup_tid],
            goal_id=goal_id,
            check_digest=True,
            ref=candidate,
            receipt_ref="WORKTREE",
            require_head_ancestor_of=candidate,
        )
        if not v_errs:
            return True
    return False

def _obligation_only_requires_hygiene(
    obligation_id: str,
    obligation: dict[str, Any],
    result: dict[str, Any],
    task_map: dict[str, dict[str, Any]],
) -> bool:
    entrypoint = str(result.get("entrypoint") or "").strip()
    if not entrypoint or not auto_exec.is_hygiene_or_meta_verify_cmd(entrypoint):
        return False
    if str(obligation.get("verification_scope") or "").strip().lower() == "hygiene":
        return True
    target_ids = _obligation_target_ids(obligation_id, obligation)
    mapped_tasks = _clause_mapped_tasks(task_map, target_ids)
    if not mapped_tasks:
        return False
    for task in mapped_tasks:
        tcmd = str(task.get("verify_cmd") or "").strip()
        if not tcmd or not auto_exec.is_hygiene_or_meta_verify_cmd(tcmd):
            return False
    return True

def _conservative_incremental_reuse_holds(
    repo_root: Path,
    task_obj: dict[str, Any],
    rpath: Path,
    candidate: str,
) -> bool:
    """Return True when zero scoped/dependency product files changed since receipt, or only unreferenced pure docs changed for a non-hygiene product task."""
    write_scope = [str(x).strip() for x in (task_obj.get("write_scope") or []) if str(x).strip()]
    try:
        rdata = json.loads(rpath.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(rdata, dict):
        return False
    receipt_head_sha = str(rdata.get("head_sha") or "").strip()
    receipt_digest = str(rdata.get("product_tree_digest") or "").strip()
    if not receipt_head_sha or not receipt_digest or not re.fullmatch(r"[0-9a-f]{40}", receipt_head_sha):
        return False
    head_type = _release_git(repo_root, "cat-file", "-t", receipt_head_sha)
    if head_type.returncode != 0 or head_type.stdout.strip() != b"commit":
        return False

    verified_ref = ""
    try:
        if auto_exec.compute_product_tree_digest(repo_root, ref=receipt_head_sha) == receipt_digest:
            verified_ref = receipt_head_sha
    except ValueError:
        verified_ref = ""

    if not verified_ref:
        try:
            rel_receipt = rpath.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            rel_receipt = ""
        if rel_receipt:
            log_proc = _release_git(repo_root, "log", "-n", "1", "--format=%H", candidate, "--", rel_receipt)
            commit_sha = log_proc.stdout.decode("utf-8", errors="replace").strip() if log_proc.returncode == 0 else ""
            if commit_sha and re.fullmatch(r"[0-9a-f]{40}", commit_sha):
                try:
                    if auto_exec.compute_product_tree_digest(repo_root, ref=commit_sha) == receipt_digest:
                        verified_ref = commit_sha
                except ValueError:
                    verified_ref = ""

    if not verified_ref:
        return False
    anc = _release_git(repo_root, "merge-base", "--is-ancestor", verified_ref, candidate)
    if anc.returncode != 0:
        return False

    diff_proc = _release_git(
        repo_root, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", verified_ref, candidate, "--"
    )
    if diff_proc.returncode != 0:
        return False
    changed_product = [
        p
        for p in (os.fsdecode(raw) for raw in diff_proc.stdout.split(b"\0") if raw)
        if p != ".agents" and not p.startswith(".agents/")
    ]
    if not changed_product:
        return True

    proto_cfg = _PROTO.load_config(repo_root).get("protocol") or {}
    doc_only_globs = [str(g).strip() for g in (proto_cfg.get("doc_only_globs") or []) if str(g).strip()]
    protected_docs = [
        coordination._normalize_rel_path(str(x).strip())
        for x in (proto_cfg.get("protected_docs") or [])
        if str(x).strip()
    ]
    shared_norm = [
        coordination._normalize_rel_path(x)
        for x in coordination.DEFAULT_SHARED_CONTRACT_PATHS
        if coordination._normalize_rel_path(x)
    ]
    norm_scope = [coordination._normalize_rel_path(x) for x in write_scope if coordination._normalize_rel_path(x)]
    deps = (
        coordination.extract_static_import_dependencies(repo_root, verified_ref, norm_scope)
        | coordination.extract_static_import_dependencies(repo_root, candidate, norm_scope)
    ) if norm_scope else set()

    task_cmd = str(task_obj.get("verify_cmd") or "").strip()
    task_cmd_l = task_cmd.lower()
    is_non_hygiene_product_cmd = (
        bool(task_cmd)
        and not auto_exec.is_hygiene_or_meta_verify_cmd(task_cmd)
        and not any(tok in task_cmd_l for tok in ("hygiene_check", "markdownlint", "mdl ", "vale ", "lychee", "doclint"))
    )
    task_touches_docs = any(
        any(_PROTO._matches_glob(s, g) for g in doc_only_globs)
        for s in norm_scope
    )

    all_pure_unreferenced_docs = bool(doc_only_globs)
    for rel in changed_product:
        norm_rel = coordination._normalize_rel_path(rel)
        is_doc = any(_PROTO._matches_glob(norm_rel, g) for g in doc_only_globs)
        is_protected = any(_PROTO._matches_glob(norm_rel, pd) or norm_rel == pd for pd in protected_docs)
        is_shared_or_cfg = (
            coordination._path_matches_any_scope(norm_rel, shared_norm)
            or Path(norm_rel).name in coordination.BUILD_TEST_CONFIG_FILENAMES
        )
        is_referenced = (norm_rel in deps) or (
            bool(norm_scope) and coordination._path_matches_any_scope(norm_rel, norm_scope)
        )
        if not is_doc or is_protected or is_shared_or_cfg or is_referenced:
            all_pure_unreferenced_docs = False
            break

    if all_pure_unreferenced_docs and is_non_hygiene_product_cmd and not task_touches_docs:
        return True

    if not norm_scope or not is_non_hygiene_product_cmd:
        return False

    for rel in changed_product:
        norm_rel = coordination._normalize_rel_path(rel)
        if (
            norm_rel in deps
            or coordination._path_matches_any_scope(norm_rel, norm_scope)
            or coordination._path_matches_any_scope(norm_rel, shared_norm)
            or any(_PROTO._matches_glob(norm_rel, pd) or norm_rel == pd for pd in protected_docs)
            or Path(norm_rel).name in coordination.BUILD_TEST_CONFIG_FILENAMES
        ):
            return False
    return True


_NON_PASS_STRUCTURED_STATES = frozenset(
    {"NOT_RUN", "UNKNOWN", "BLOCKED", "UNAVAILABLE", "NOT_INSTALLED", "SKIPPED", "FAIL", "FAILED", "PARTIAL", "PARTIAL_WITH_GAPS"}
)
_STRUCTURED_STATE_KEYS = ("status", "verdict", "execution", "availability")


def _validate_structured_evidence_contract(
    repo_root: Path,
    obligation: dict[str, Any],
    result: dict[str, Any],
    *,
    expected_candidate_sha: str,
) -> str | None:
    """Validate OBSERVED/PASS against structured evidence schema and obligation contract (no prose regex matching)."""
    req_ev = obligation.get("required_evidence")
    req_ev_dict = req_ev if isinstance(req_ev, dict) else {}

    art_rel = str(result.get("artifact") or "").strip()
    if not art_rel:
        return "missing artifact path for structured evidence validation" if req_ev_dict else None

    art_path = (repo_root / art_rel).resolve()
    try:
        art_path.relative_to(repo_root.resolve())
    except ValueError:
        return None
    if not art_path.is_file():
        return None

    suffix = art_path.suffix.lower()
    if req_ev_dict.get("require_structured_artifact") is True and suffix != ".json":
        return f"obligation requires structured JSON evidence artifact, got {art_rel!r}"

    if suffix != ".json":
        return None
    # verify-*.json receipts are already strictly validated via validate_verify_receipt.
    if art_path.name.startswith("verify-"):
        return None

    try:
        doc = json.loads(art_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return f"cited JSON artifact {art_rel} is unreadable/invalid JSON: {exc}"
    if not isinstance(doc, dict):
        return f"cited JSON artifact {art_rel} must be a JSON object"

    # 1. Check top-level structured state fields against OBSERVED/PASS claim
    for key in _STRUCTURED_STATE_KEYS:
        val = doc.get(key)
        if isinstance(val, str) and val.strip().upper() in _NON_PASS_STRUCTURED_STATES:
            return f"cited artifact {art_rel} declares {key}={val!r}, which contradicts OBSERVED/PASS"

    # 2. Check optional nested summary structured state
    summary = doc.get("summary")
    if isinstance(summary, dict):
        for key in _STRUCTURED_STATE_KEYS:
            val = summary.get(key)
            if isinstance(val, str) and val.strip().upper() in _NON_PASS_STRUCTURED_STATES:
                return f"cited artifact {art_rel} declares summary.{key}={val!r}, which contradicts OBSERVED/PASS"

    # 3. Optional candidate_sha binding inside structured evidence
    ev_cand = doc.get("candidate_sha")
    if ev_cand is not None and str(ev_cand).strip() != expected_candidate_sha:
        return f"cited artifact {art_rel} candidate_sha={ev_cand!r} != release candidate {expected_candidate_sha!r}"

    # 4. Obligation-declared required_keys
    req_keys = req_ev_dict.get("required_keys")
    if isinstance(req_keys, list):
        missing = [str(k) for k in req_keys if k not in doc or doc.get(k) in (None, "", [], {})]
        if missing:
            return f"cited artifact {art_rel} missing required contract keys: {', '.join(missing)}"

    # 5. Obligation-declared min_distinct_harnesses (e.g. dual-harness obligations)
    min_h = req_ev_dict.get("min_distinct_harnesses")
    if isinstance(min_h, int) and min_h > 0:
        runs = doc.get("harness_runs")
        if not isinstance(runs, list):
            return f"cited artifact {art_rel} missing structured harness_runs list (need >= {min_h})"
        passing_harnesses = {
            str(r.get("harness") or "").strip().lower()
            for r in runs
            if isinstance(r, dict)
            and str(r.get("harness") or "").strip()
            and r.get("executed") is True
            and str(r.get("status") or "").strip().upper() == "PASS"
        }
        if len(passing_harnesses) < min_h:
            return (
                f"cited artifact {art_rel} proves only {len(passing_harnesses)} passing harness(es) "
                f"{sorted(passing_harnesses)}, obligation requires >= {min_h}"
            )

    return None


def check_release(
    repo_root: Path,
    goal_id: str,
    *,
    parsed_tasks: dict[str, Any] | None = None,
    require_verify_proof: bool = True,
) -> list[str]:
    """Check recorded release eligibility for a product candidate and its Goal."""
    repo_root = Path(repo_root).resolve()
    gid_opt = str(goal_id or "").strip() or None
    try:
        baseline = _release_record(repo_root, "ACCEPTANCE.json", goal_id=gid_opt)
        receipt = _release_record(repo_root, "RELEASE.json", goal_id=gid_opt)
        if baseline.get("goal_id") != goal_id or receipt.get("goal_id") != goal_id or not goal_id:
            return ["release: acceptance baseline and receipt must match the current goal_id"]
        candidate = receipt.get("candidate")
        if not isinstance(candidate, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", candidate):
            return ["release: candidate must be a full Git commit ID"]
        resolved = _release_git(repo_root, "cat-file", "-t", candidate)
        if resolved.returncode or resolved.stdout.strip() != b"commit":
            return ["release: candidate commit unavailable"]
        drift = _candidate_changes(repo_root, candidate, goal_id=gid_opt)
        if drift:
            return [f"release: candidate differs from current product or baseline: {', '.join(drift)}"]
        # Read the anchored requirements; the comparison already checks index and worktree.
        goal = (_PROTO._resolve_goal_dir(repo_root, goal_id=gid_opt) / "GOAL.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
        return [f"release: {exc}"]

    clauses = set(re.findall(r"\b([A-Z][A-Z0-9]*\d+-C\d+)\b", goal))
    obligations = baseline.get("obligations")
    results = receipt.get("results")
    if not clauses or not isinstance(obligations, dict) or not clauses <= obligations.keys():
        return ["release: the baseline must cover every numbered Goal clause"]
    if not isinstance(results, dict):
        return ["release: results must be an object keyed by obligation ID"]

    task_map: dict[str, dict[str, Any]] = {}
    if parsed_tasks is not None:
        task_map = {str(t.get("id", "")).strip(): t for t in parsed_tasks.get("tasks", []) if isinstance(t, dict)}
    else:
        tp = _PROTO._resolve_goal_dir(repo_root, goal_id=gid_opt) / "TASKS.yaml"
        if tp.is_file():
            doc = _PROTO.parse_tasks_yaml(tp.read_text(encoding="utf-8"))
            task_map = {str(t.get("id", "")).strip(): t for t in doc.get("tasks", []) if isinstance(t, dict)}
    ev_dir = _PROTO._resolve_goal_dir(repo_root, goal_id=gid_opt) / "evidence"

    errors: list[str] = []
    applicable: set[str] = set()
    has_target = False
    for obligation_id, obligation in obligations.items():
        prefix = f"release: {obligation_id}"
        if not isinstance(obligation, dict) or not _release_text(obligation.get("criterion")):
            errors.append(f"{prefix}: missing criterion")
            continue
        applicability = obligation.get("applicability")
        if "independent" in obligation and type(obligation["independent"]) is not bool:
            errors.append(f"{prefix}: independent must be a boolean")
            continue
        if applicability == "NOT_APPLICABLE":
            if not all(_release_text(obligation.get(key)) for key in ("reason", "authority_ref")):
                errors.append(f"{prefix}: non-applicability requires a reason and authority reference")
            continue
        if applicability != "REQUIRED" or obligation.get("environment") not in ("TARGET", "CONTROLLED"):
            errors.append(f"{prefix}: invalid applicability or required environment")
            continue
        applicable.add(obligation_id)
        has_target |= obligation["environment"] == "TARGET"
        result = results.get(obligation_id)
        if not isinstance(result, dict):
            errors.append(f"{prefix}: missing result")
            continue
        if result.get("execution") != "OBSERVED" or result.get("verdict") != "PASS":
            errors.append(f"{prefix}: needs OBSERVED/PASS; got {result.get('execution')!r}/{result.get('verdict')!r}")
            continue
        if result.get("environment") != obligation["environment"]:
            errors.append(f"{prefix}: evidence environment does not match the baseline")
            continue
        if not all(_release_text(result.get(key)) for key in ("entrypoint", "observation", "verifier")):
            errors.append(f"{prefix}: missing entrypoint, observation or verifier")
            continue
        if obligation.get("independent") is True:
            producer = result.get("producer")
            if not _release_text(producer) or producer.strip() == result["verifier"].strip():
                errors.append(f"{prefix}: independent verification requires distinct producer and verifier")
                continue
        if not _release_artifact(repo_root, result, phase="acceptance", expected_candidate_sha=candidate):
            errors.append(f"{prefix}: missing, out-of-scope or changed evidence artifact")
        else:
            contract_err = _validate_structured_evidence_contract(
                repo_root,
                obligation,
                result,
                expected_candidate_sha=candidate,
            )
            if contract_err:
                errors.append(f"{prefix}: evidence contract mismatch: {contract_err}")
        if _release_artifact(repo_root, result, phase="acceptance", expected_candidate_sha=candidate) and obligation["environment"] == "TARGET":
            art_rel = str(result.get("artifact") or "").strip()
            art_name = Path(art_rel).name
            if art_name.startswith("verify-") and art_name.endswith(".json"):
                art_cmd = _read_verify_receipt_cmd(repo_root, art_rel)
                if art_cmd and auto_exec.is_hygiene_or_meta_verify_cmd(art_cmd):
                    if not _has_non_hygiene_supporting_verify_receipt(
                        repo_root,
                        obligation_id,
                        obligation,
                        result,
                        ev_dir=ev_dir,
                        task_map=task_map,
                        goal_id=goal_id,
                        candidate=candidate,
                    ) and not _obligation_only_requires_hygiene(obligation_id, obligation, result, task_map):
                        errors.append(
                            f"{prefix}: hygiene/meta-only verify receipt {art_rel} cannot substitute for REQUIRED TARGET product verification"
                        )
    if not has_target:
        errors.append("release: the baseline requires at least one applicable TARGET obligation")
    unexpected = sorted(results.keys() - applicable)
    if unexpected:
        errors.append(f"release: results for unknown or inapplicable obligations: {', '.join(unexpected)}")

    # Candidate-bound verify_cmd execution proof checks on existing verify-*.json receipts
    # and required T998 convergence proof when --require-verify-proof is enabled.
    verify_receipts = sorted(ev_dir.glob("verify-*.json")) if ev_dir.is_dir() else []
    t998_receipt_path = ev_dir / "verify-T998.json"
    has_t998_receipt = t998_receipt_path.is_file()
    t998_receipt_cmd = ""
    if has_t998_receipt:
        try:
            _t998_doc = json.loads(t998_receipt_path.read_text(encoding="utf-8"))
            if isinstance(_t998_doc, dict):
                t998_receipt_cmd = str(_t998_doc.get("verify_cmd") or "").strip()
        except (OSError, ValueError):
            t998_receipt_cmd = ""
    try:
        candidate_tree_digest = auto_exec.compute_product_tree_digest(repo_root, ref=candidate)
    except ValueError:
        candidate_tree_digest = ""
    fresh_candidate_product_cmds: list[str] = []
    if candidate_tree_digest:
        for _rp in verify_receipts:
            try:
                _rdoc = json.loads(_rp.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(_rdoc, dict):
                continue
            _rcmd = str(_rdoc.get("verify_cmd") or "").strip()
            if (
                _rdoc.get("exit_code") == 0
                and str(_rdoc.get("product_tree_digest") or "").strip() == candidate_tree_digest
                and _rcmd
                and not auto_exec.is_hygiene_or_meta_verify_cmd(_rcmd)
            ):
                fresh_candidate_product_cmds.append(_rcmd)
    checked_tids: set[str] = set()
    for rpath in verify_receipts:
        tid = rpath.stem[len("verify-"):]
        if tid not in task_map:
            errors.append(f"release: verify-proof: unknown task_id {tid!r} in {rpath.name}")
            continue
        task_cmd = str(task_map[tid].get("verify_cmd") or "").strip()
        is_meta_t999 = (tid == "T999") and auto_exec.is_meta_release_verify_cmd("T999", task_cmd)
        enforce_digest = True
        if tid != "T998" and not is_meta_t999:
            if tid in {"T000", "T001"} and has_t998_receipt:
                enforce_digest = False
            elif (
                has_t998_receipt
                and t998_receipt_cmd
                and not auto_exec.is_hygiene_or_meta_verify_cmd(t998_receipt_cmd)
                and auto_exec.verify_cmd_subsumes(t998_receipt_cmd, task_cmd)
            ):
                enforce_digest = False
            elif task_cmd and any(auto_exec.verify_cmd_subsumes(fc, task_cmd) for fc in fresh_candidate_product_cmds):
                enforce_digest = False
            elif _conservative_incremental_reuse_holds(repo_root, task_map[tid], rpath, candidate):
                enforce_digest = False
        v_errs = _PROTO.validate_verify_receipt(
            repo_root,
            tid,
            task_map[tid],
            goal_id=goal_id,
            check_digest=enforce_digest,
            ref=candidate,
            receipt_ref="WORKTREE",
            require_head_ancestor_of=None if is_meta_t999 else candidate,
            require_head_descendant_of=candidate if is_meta_t999 else None,
        )
        errors.extend(f"release: {e}" for e in v_errs)
        checked_tids.add(tid)

    if require_verify_proof:
        if "T998" in task_map:
            t998_cmd = str(task_map["T998"].get("verify_cmd") or "").strip()
            if "T998" not in checked_tids and t998_cmd and not auto_exec.is_meta_release_verify_cmd("T998", t998_cmd):
                rref = "WORKTREE" if (ev_dir / "verify-T998.json").is_file() else candidate
                v_errs = _PROTO.validate_verify_receipt(
                    repo_root,
                    "T998",
                    task_map["T998"],
                    goal_id=goal_id,
                    check_digest=True,
                    ref=candidate,
                    receipt_ref=rref,
                    require_head_ancestor_of=candidate,
                )
                errors.extend(f"release: {e}" for e in v_errs)
        else:
            for tid in sorted(task_map):
                t_obj = task_map[tid]
                if t_obj.get("status") != "DONE" or tid in checked_tids:
                    continue
                t_cmd = str(t_obj.get("verify_cmd") or "").strip()
                if t_cmd and not auto_exec.is_meta_release_verify_cmd(tid, t_cmd):
                    rref = "WORKTREE" if (ev_dir / f"verify-{tid}.json").is_file() else candidate
                    v_errs = _PROTO.validate_verify_receipt(
                        repo_root,
                        tid,
                        t_obj,
                        goal_id=goal_id,
                        check_digest=True,
                        ref=candidate,
                        receipt_ref=rref,
                        require_head_ancestor_of=candidate,
                    )
                    errors.extend(f"release: {e}" for e in v_errs)

    return errors

def cmd_complete_release(
    repo_root: Path,
    *,
    goal_id: str | None = None,
    merge_sha: str = "",
    fetch: bool = True,
    write_commit_msg: Path | None = None,
    as_json: bool = False,
    now: datetime | None = None,
) -> int:
    """Protected release completion command for both legacy lock.json and unified coordination.json."""
    repo_root = Path(repo_root).resolve()
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    clean_merge_sha = str(merge_sha or "").strip()

    def _emit(ok: bool, data: dict[str, Any], code: int) -> int:
        data["ok"] = ok
        if as_json:
            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            if ok:
                print(
                    f"[proto] complete-release OK: goal={data.get('goal_id', '')} "
                    f"layout={data.get('layout', '')} status={data.get('status', '')}"
                )
            else:
                for err in data.get("errors") or []:
                    print(f"[proto] FAIL: {err}")
        return code

    if coordination.is_unified_state(repo_root):
        try:
            coord = coordination._ensure_coord_defaults(coordination.load_coordination(repo_root))
        except Exception as exc:
            return _emit(False, {"errors": [f"Unable to load {coordination.COORDINATION_REL}: {exc}"]}, 1)
        active_goals = coord.get("active_goals") or {}
        if not isinstance(active_goals, dict) or not active_goals:
            return _emit(False, {"errors": ["No active goals in .agents/coordination.json."]}, 1)
        req_gid = str(goal_id or "").strip()
        if req_gid:
            if req_gid not in active_goals:
                return _emit(
                    False,
                    {"errors": [f"Goal {req_gid!r} is not registered in {coordination.COORDINATION_REL} active_goals."]},
                    1,
                )
            resolved_gid = req_gid
        else:
            resolved_gid = coordination._resolve_default_goal_id(coord)
            if not resolved_gid or resolved_gid not in active_goals:
                resolved_gid = sorted(active_goals)[0]

        for uk, lobj in (coord.get("leases") or {}).items():
            if not isinstance(lobj, dict):
                continue
            lease_gid = str(lobj.get("goal_id") or "").strip()
            if lease_gid != resolved_gid and not str(uk).startswith(f"{resolved_gid}/"):
                continue
            lstate = coordination._lease_state(lobj)
            if coordination._is_lease_active(lobj, now_utc) and lstate not in {"RELEASING", "COMPLETED"}:
                return _emit(
                    False,
                    {
                        "errors": [
                            f"ACTIVE_LEASE_BLOCKS_COMPLETION: Active lease {uk!r} held by "
                            f"{lobj.get('owner', '')} blocks complete-release."
                        ],
                        "goal_id": resolved_gid,
                    },
                    1,
                )

        goal_entry = active_goals.get(resolved_gid) if isinstance(active_goals.get(resolved_gid), dict) else {}
        goal_rel = str(goal_entry.get("goal_dir") or f"{coordination.GOALS_DIR_REL}/{resolved_gid}").rstrip("/")
        tasks_path = repo_root / goal_rel / "TASKS.yaml"
        if not tasks_path.is_file():
            return _emit(False, {"errors": [f"Missing {goal_rel}/TASKS.yaml"], "goal_id": resolved_gid}, 1)
        parsed = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))

        goal_dir_path = repo_root / goal_rel
        is_release_gated = (
            (goal_dir_path / "ACCEPTANCE.json").exists()
            or (goal_dir_path / "RELEASE.json").exists()
            or any(str(t.get("id") or "").strip() == "T999" for t in parsed.get("tasks", []) if isinstance(t, dict))
        )
        inv_errs = _PROTO.check_invariants(repo_root, require_release=is_release_gated)
        rel_errs = _PROTO._release_task_errors(repo_root, parsed, require=is_release_gated)
        if not is_release_gated and any(
            str(t.get("status") or "").strip() not in {"DONE", "DEFERRED"}
            for t in parsed.get("tasks", [])
            if isinstance(t, dict)
        ):
            rel_errs.append("release: current Goal still has unfinished tasks")
        all_errs = list(dict.fromkeys([*inv_errs, *rel_errs]))
        if all_errs:
            return _emit(False, {"errors": all_errs, "goal_id": resolved_gid}, 1)

        delivery_info, delivery_errs = _PROTO._verify_delivery_fact(
            repo_root,
            resolved_gid=resolved_gid,
            goal_rel=goal_rel,
            clean_merge_sha=clean_merge_sha,
            fetch=fetch,
            is_unified=True,
        )
        if delivery_errs or delivery_info is None:
            return _emit(False, {"errors": delivery_errs, "goal_id": resolved_gid}, 1)

        if not isinstance(coord["active_goals"].get(resolved_gid), dict):
            coord["active_goals"][resolved_gid] = {}
        coord["active_goals"][resolved_gid]["status"] = "COMPLETED"
        coord["active_goals"][resolved_gid]["completed_at"] = _PROTO._format_iso_utc(now_utc)
        coord["active_goals"][resolved_gid]["delivery_ref"] = delivery_info["delivery_ref"]
        coord["active_goals"][resolved_gid]["delivery_sha"] = delivery_info["delivery_sha"]
        coord["active_goals"][resolved_gid]["delivery_provider"] = delivery_info["delivery_provider"]
        coord["active_goals"][resolved_gid]["delivery_verification"] = delivery_info["delivery_verification"]
        if clean_merge_sha:
            coord["active_goals"][resolved_gid]["merge_sha"] = clean_merge_sha
        coordination.save_coordination(repo_root, coord)

        if write_commit_msg is not None:
            write_commit_msg.parent.mkdir(parents=True, exist_ok=True)
            msg = f"chore(release): complete release for {resolved_gid}\n"
            if clean_merge_sha:
                msg += f"\nmerge_sha: {clean_merge_sha}\n"
            write_commit_msg.write_text(msg, encoding="utf-8")
        return _emit(
            True,
            {
                "layout": "unified",
                "goal_id": resolved_gid,
                "status": "COMPLETED",
                "completed_at": _PROTO._format_iso_utc(now_utc),
                "merge_sha": clean_merge_sha,
                **delivery_info,
            },
            0,
        )

    # Legacy layout (.agents/lock.json)
    lock_path = repo_root / ".agents/lock.json"
    if not lock_path.is_file():
        return _emit(False, {"errors": ["Missing .agents/lock.json"]}, 1)
    lock, expired = _PROTO._load_lock_state(repo_root, now=now_utc)
    status = str(lock.get("status") or "").strip()
    if status == "locked" and not expired:
        return _emit(
            False,
            {
                "errors": [
                    f"ACTIVE_LEASE_BLOCKS_COMPLETION: Active lock held by {lock.get('owner', '')} "
                    f"on {lock.get('task_id', '')} blocks complete-release."
                ]
            },
            1,
        )
    if status not in {"unlocked", "releasing", "completed"} and not (status == "locked" and expired):
        return _emit(
            False,
            {"errors": [f"INVALID_LOCK_STATUS: Cannot complete release from lock status {status!r}."]},
            1,
        )

    tasks_path = repo_root / ".agents/current/TASKS.yaml"
    if not tasks_path.is_file():
        return _emit(False, {"errors": ["Missing .agents/current/TASKS.yaml"]}, 1)
    parsed = _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8"))
    resolved_gid = str(parsed.get("goal_id") or goal_id or "").strip()

    goal_dir_path = repo_root / ".agents/current"
    is_release_gated = (
        (goal_dir_path / "ACCEPTANCE.json").exists()
        or (goal_dir_path / "RELEASE.json").exists()
        or any(str(t.get("id") or "").strip() == "T999" for t in parsed.get("tasks", []) if isinstance(t, dict))
    )
    inv_errs = _PROTO.check_invariants(repo_root, require_release=is_release_gated)
    rel_errs = _PROTO._release_task_errors(repo_root, parsed, require=is_release_gated)
    if not is_release_gated and any(
        str(t.get("status") or "").strip() not in {"DONE", "DEFERRED"}
        for t in parsed.get("tasks", [])
        if isinstance(t, dict)
    ):
        rel_errs.append("release: current Goal still has unfinished tasks")
    all_errs = list(dict.fromkeys([*inv_errs, *rel_errs]))
    if all_errs:
        return _emit(False, {"errors": all_errs, "goal_id": resolved_gid}, 1)

    delivery_info, delivery_errs = _PROTO._verify_delivery_fact(
        repo_root,
        resolved_gid=resolved_gid,
        goal_rel=".agents/current",
        clean_merge_sha=clean_merge_sha,
        fetch=fetch,
        is_unified=False,
    )
    if delivery_errs or delivery_info is None:
        return _emit(False, {"errors": delivery_errs, "goal_id": resolved_gid}, 1)

    token = int(lock.get("fencing_token", 0) or 0)
    completed_lock: dict[str, Any] = {
        "schema_version": 2,
        "status": "completed",
        "owner": "",
        "task_id": "",
        "fencing_token": token,
        "acquired_at": "",
        "heartbeat_at": "",
        "expire_at": "",
        "completed_at": _PROTO._format_iso_utc(now_utc),
        "delivery_ref": delivery_info["delivery_ref"],
        "delivery_sha": delivery_info["delivery_sha"],
        "delivery_provider": delivery_info["delivery_provider"],
        "delivery_verification": delivery_info["delivery_verification"],
    }
    if clean_merge_sha:
        completed_lock["merge_sha"] = clean_merge_sha
    _PROTO._write_lock_state(repo_root, completed_lock)

    if write_commit_msg is not None:
        write_commit_msg.parent.mkdir(parents=True, exist_ok=True)
        msg = f"chore(release): complete release for {resolved_gid or 'current-goal'} epoch {token}\n"
        if clean_merge_sha:
            msg += f"\nmerge_sha: {clean_merge_sha}\n"
        write_commit_msg.write_text(msg, encoding="utf-8")
    return _emit(
        True,
        {
            "layout": "legacy",
            "goal_id": resolved_gid,
            "status": "completed",
            "fencing_token": token,
            "completed_at": _PROTO._format_iso_utc(now_utc),
            "merge_sha": clean_merge_sha,
            **delivery_info,
        },
        0,
    )

def cmd_inspect_authority(repo_root: Path, *, remote: str = "origin", as_json: bool = False) -> int:
    cfg = _PROTO.load_config(repo_root)
    info = hosting.detect_git_authority(repo_root, remote=remote, config=cfg)
    if as_json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] authority provider={info['provider']} transport={info['transport']} "
            f"remote={info['remote']} slug={info['repo_slug']} integration={info['integration_branch']}"
        )
    return 0

def cmd_setup_bare_guard(
    repo_root: Path,
    *,
    bare_repo: str | Path,
    default_branch: str = "main",
    as_json: bool = False,
) -> int:
    bare_path = _PROTO._resolve_repo_path(repo_root, bare_repo)
    if not bare_path.is_dir():
        payload = {"status": "ERROR", "error": f"Bare repo path not found: {bare_path}"}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {payload['error']}")
        return 1
    hook_path = hosting.install_bare_receive_hook(bare_path, default_branch=default_branch)
    payload = {
        "status": "INSTALLED",
        "bare_repo": str(bare_path),
        "default_branch": default_branch,
        "hook_path": str(hook_path),
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[proto] setup-bare-guard installed {hook_path} (protected: refs/heads/{default_branch})")
    return 0

_INTEGRATION_POST_CANDIDATE_ALLOWED_EXACT = frozenset({
    ".agents/current/RELEASE.json",
    ".agents/current/TASKS.yaml",
    ".agents/current/PROGRESS.jsonl",
    ".agents/current/HANDOFF.md",
    ".agents/lock.json",
    coordination.COORDINATION_REL,
    ".agents/project-state.json",
})

_INTEGRATION_POST_CANDIDATE_ALLOWED_PREFIXES = (".agents/current/evidence/",)

def _verify_integration_candidate_binding(
    git_dir: Path,
    *,
    repo_root: Path,
    candidate_sha: str,
    target_sha: str,
    target_label: str,
) -> str:
    """Strictly bind an integration target commit to the accepted RELEASE.json candidate.

    Rejects missing candidate SHA, non-descendant target, any product_tree_digest
    drift, any unverified post-candidate diff outside release-seal metadata, or any
    mismatch against the validated local RELEASE.json.
    """
    if not candidate_sha:
        raise ValueError("CANDIDATE_MISSING: RELEASE.json must specify a non-empty candidate SHA")

    anc = hosting._run_git(git_dir, "merge-base", "--is-ancestor", candidate_sha, target_sha, check=False)
    if anc.returncode != 0:
        raise ValueError(
            f"CANDIDATE_NOT_IN_TARGET: RELEASE.json candidate {candidate_sha[:12]} "
            f"is not an ancestor of {target_label} ({target_sha[:12]})"
        )

    cand_digest = _PROTO.compute_product_tree_digest(git_dir, ref=candidate_sha)
    target_digest = _PROTO.compute_product_tree_digest(git_dir, ref=target_sha)
    if target_digest != cand_digest:
        raise ValueError(
            f"CANDIDATE_CONTENT_MISMATCH: {target_label} ({target_sha[:12]}) product_tree_digest "
            f"{target_digest[:12]} differs from accepted RELEASE.json candidate "
            f"{candidate_sha[:12]} ({cand_digest[:12]})"
        )

    diff_proc = hosting._run_git(
        git_dir, "diff", "--no-renames", "--name-only", "-z", candidate_sha, target_sha, "--", check=False
    )
    if diff_proc.returncode != 0:
        raise ValueError(
            f"CANDIDATE_DIFF_FAILED: unable to diff {candidate_sha[:12]}..{target_sha[:12]} in {git_dir}"
        )
    goal_rel = _PROTO._resolve_goal_rel(repo_root).rstrip("/")
    allowed_exact = set(_INTEGRATION_POST_CANDIDATE_ALLOWED_EXACT) | {
        f"{goal_rel}/RELEASE.json",
        f"{goal_rel}/TASKS.yaml",
        f"{goal_rel}/PROGRESS.jsonl",
        f"{goal_rel}/HANDOFF.md",
    }
    allowed_prefixes = _INTEGRATION_POST_CANDIDATE_ALLOWED_PREFIXES + (
        f"{goal_rel}/evidence/",
    )
    disallowed: list[str] = []
    for raw_path in diff_proc.stdout.split("\0"):
        if not raw_path:
            continue
        if raw_path in allowed_exact or any(
            raw_path.startswith(prefix) for prefix in allowed_prefixes
        ):
            continue
        disallowed.append(raw_path)
    if disallowed:
        raise ValueError(
            f"CANDIDATE_CONTENT_MISMATCH: {target_label} ({target_sha[:12]}) contains unverified "
            f"post-candidate changes outside release-seal metadata: {', '.join(sorted(disallowed))}"
        )

    release_rel = f"{goal_rel}/RELEASE.json"
    local_release_bytes = (repo_root / release_rel).read_bytes()
    target_rel_proc = subprocess.run(
        ["git", "-c", "credential.helper=", "show", f"{target_sha}:{release_rel}"],
        cwd=git_dir,
        capture_output=True,
        check=False,
    )
    if target_rel_proc.returncode != 0:
        raise ValueError(
            f"RELEASE_JSON_MISSING_IN_TARGET: {target_label} ({target_sha[:12]}) does not contain "
            f"{release_rel}"
        )
    if target_rel_proc.stdout != local_release_bytes:
        raise ValueError(
            f"RELEASE_JSON_MISMATCH: {target_label} ({target_sha[:12]}) {release_rel} "
            f"does not match validated local RELEASE.json"
        )

    return target_digest

def cmd_integrate_bare(
    repo_root: Path,
    *,
    bare_repo: str | Path,
    source_ref: str = "refs/heads/dev/auto-dev",
    target_branch: str = "main",
    expected_old_sha: str = "",
    as_json: bool = False,
) -> int:
    policy = _PROTO._load_project_policy(repo_root)
    if policy["explicit_stop"] or policy["authorization_revoked"]:
        why = "explicit_stop" if policy["explicit_stop"] else "authorization_revoked"
        payload = {
            "status": "REJECTED",
            "reason": f"STOP_REVOKED ({why}): bare integration blocked.",
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {payload['reason']}")
        return 1

    errs = _PROTO.check_invariants(repo_root, require_release=True, require_verify_proof=True)
    if errs:
        payload = {
            "status": "REJECTED",
            "reason": "RELEASE_GATE_FAILED",
            "errors": errs,
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print("[proto] FAIL: integrate-bare rejected (RELEASE/invariant check failed):")
            for e in errs:
                print(f"  - {e}")
        return 1

    bare_path = _PROTO._resolve_repo_path(repo_root, bare_repo)
    if not bare_path.is_dir():
        payload = {"status": "REJECTED", "reason": f"Bare repo path not found: {bare_path}"}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {payload['reason']}")
        return 1

    try:
        release_rec = _release_record(repo_root, "RELEASE.json")
        candidate_sha = str(release_rec.get("candidate") or "").strip()
        src_proc = hosting._run_git(bare_path, "rev-parse", "--verify", source_ref, check=False)
        if src_proc.returncode != 0 or not src_proc.stdout.strip():
            raise ValueError(f"Unable to resolve source_ref {source_ref!r} in {bare_path}")
        source_sha = src_proc.stdout.strip()
        product_tree_digest = _verify_integration_candidate_binding(
            bare_path,
            repo_root=repo_root,
            candidate_sha=candidate_sha,
            target_sha=source_sha,
            target_label=source_ref,
        )
        old_sha = str(expected_old_sha or "").strip()
        if not old_sha:
            cur_proc = hosting._run_git(
                bare_path, "rev-parse", "--verify", f"refs/heads/{target_branch}", check=False
            )
            if cur_proc.returncode != 0 or not cur_proc.stdout.strip():
                raise ValueError(f"Unable to resolve refs/heads/{target_branch} in {bare_path}")
            old_sha = cur_proc.stdout.strip()
        result = hosting.controlled_bare_integrate(
            bare_path,
            source_ref=source_sha,
            target_branch=target_branch,
            expected_old_sha=old_sha,
        )
        if result.get("confirmed_sha") != source_sha:
            raise RuntimeError(
                f"IMMUTABLE_SHA_MISMATCH: integrated {result.get('confirmed_sha')} != verified {source_sha}"
            )
        result["bare_repo"] = str(bare_path)
        result["source_ref"] = source_ref
        result["source_sha"] = source_sha
        result["candidate"] = candidate_sha
        result["product_tree_digest"] = product_tree_digest
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        payload = {"status": "REJECTED", "reason": str(exc)}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {exc}")
        return 1

    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] integrate-bare {result['target_ref']} "
            f"{result['old_sha'][:12]} -> {result['confirmed_sha'][:12]} (INTEGRATED)"
        )
    return 0

def cmd_integrate_gitea(
    repo_root: Path,
    *,
    url: str,
    repo: str,
    pr_number: int,
    head_sha: str,
    status_context: str = "forge/protocol-gate",
    as_json: bool = False,
) -> int:
    policy = _PROTO._load_project_policy(repo_root)
    if policy["explicit_stop"] or policy["authorization_revoked"]:
        why = "explicit_stop" if policy["explicit_stop"] else "authorization_revoked"
        payload = {
            "status": "REJECTED",
            "reason": f"STOP_REVOKED ({why}): Gitea integration blocked.",
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {payload['reason']}")
        return 1

    errs = _PROTO.check_invariants(repo_root, require_release=True, require_verify_proof=True)
    if errs:
        payload = {
            "status": "REJECTED",
            "reason": "RELEASE_GATE_FAILED",
            "errors": errs,
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print("[proto] FAIL: integrate-gitea rejected (RELEASE/invariant check failed):")
            for e in errs:
                print(f"  - {e}")
        return 1

    token = os.environ.get("FORGE_GITEA_TOKEN", "").strip()
    if not token:
        payload = {"status": "REJECTED", "reason": "FORGE_GITEA_TOKEN is not set."}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {payload['reason']}")
        return 1

    if "/" not in str(repo or ""):
        payload = {"status": "REJECTED", "reason": f"Invalid --repo {repo!r}; expected owner/repo."}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {payload['reason']}")
        return 1
    owner, repo_name = repo.split("/", 1)

    try:
        release_rec = _release_record(repo_root, "RELEASE.json")
        candidate_sha = str(release_rec.get("candidate") or "").strip()
        product_tree_digest = _verify_integration_candidate_binding(
            repo_root,
            repo_root=repo_root,
            candidate_sha=candidate_sha,
            target_sha=head_sha,
            target_label=f"PR #{pr_number} head",
        )
        client = hosting.GiteaClient(url, token)
        status_res = client.create_commit_status(
            owner.strip(),
            repo_name.strip(),
            head_sha,
            state="success",
            context=status_context,
            description=f"Forge protocol gate verified ({head_sha[:12]})",
        )
        merge_res = client.merge_pull_request(
            owner.strip(),
            repo_name.strip(),
            int(pr_number),
            head_sha=head_sha,
        )
        if not merge_res.get("merged"):
            raise RuntimeError(f"Gitea PR #{pr_number} merge did not confirm merged=True: {merge_res!r}")
        payload = {
            "status": "INTEGRATED",
            "provider": "gitea",
            "url": url.rstrip("/"),
            "repo": repo,
            "pr_number": int(pr_number),
            "head_sha": head_sha,
            "candidate": candidate_sha,
            "product_tree_digest": product_tree_digest,
            "status_context": status_context,
            "commit_status": status_res,
            "merge": merge_res,
        }
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        payload = {"status": "REJECTED", "reason": str(exc)}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if as_json else f"[proto] FAIL: {exc}")
        return 1

    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] integrate-gitea {repo}#{pr_number} head={head_sha[:12]} "
            f"merge_commit={merge_res.get('merge_commit_sha', '')[:12]} (INTEGRATED)"
        )
    return 0

def cmd_claim_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    ttl_minutes: int = 30,
    resources_raw: str = "",
    expected_fencing_token: int | None = None,
    remote: str = "",
    branch: str = "",
    max_cas_retries: int = 5,
    as_json: bool = False,
) -> int:
    resources = [r.strip() for r in str(resources_raw or "").split(",") if r.strip()]
    goal_dir = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id)
    tasks_path = goal_dir / "TASKS.yaml"
    tasks_list = (
        _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8")).get("tasks", [])
        if tasks_path.is_file()
        else None
    )
    eff_branch = str(branch or "").strip()
    if str(remote or "").strip() and not eff_branch:
        eff_branch = str(_PROTO.load_config(repo_root).get("integration_branch") or "dev/auto-dev").strip()
    res = coordination.claim_work_unit(
        repo_root,
        goal_id=goal_id,
        task_id=task_id,
        owner=owner,
        ttl_minutes=ttl_minutes,
        resources=resources,
        expected_fencing_token=expected_fencing_token,
        tasks=tasks_list,
        remote=remote,
        branch=eff_branch,
        max_cas_retries=max_cas_retries,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] claim-unit OK: {res['unit_key']} owner={res['owner']} "
                f"lease_epoch={res['lease_epoch']} expires_at={res['expires_at']}"
            )
        else:
            print(f"[proto] claim-unit FAIL ({res.get('code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_release_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int | None = None,
    reason: str = "",
    remote: str = "",
    branch: str = "",
    max_cas_retries: int = 5,
    as_json: bool = False,
) -> int:
    eff_branch = str(branch or "").strip()
    if str(remote or "").strip() and not eff_branch:
        eff_branch = str(_PROTO.load_config(repo_root).get("integration_branch") or "dev/auto-dev").strip()
    res = coordination.release_work_unit(
        repo_root,
        goal_id=goal_id,
        task_id=task_id,
        owner=owner,
        lease_epoch=lease_epoch,
        reason=reason,
        remote=remote,
        branch=eff_branch,
        max_cas_retries=max_cas_retries,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] release-unit OK ({res.get('code')}): {res['unit_key']} "
                f"owner={res['owner']} lease_epoch={res['lease_epoch']}"
            )
        else:
            print(f"[proto] release-unit FAIL ({res.get('code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_renew_lease(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int,
    ttl_minutes: int = 30,
    as_json: bool = False,
) -> int:
    res = coordination.renew_work_unit_lease(
        repo_root,
        goal_id=goal_id,
        task_id=task_id,
        owner=owner,
        lease_epoch=lease_epoch,
        ttl_minutes=ttl_minutes,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] renew-lease OK: {res['unit_key']} lease_epoch={res['lease_epoch']} "
                f"expires_at={res['expires_at']}"
            )
        else:
            print(f"[proto] renew-lease FAIL ({res.get('code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_seal_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int,
    artifact_id: str = "",
    artifact_digest: str = "",
    verification_digest: str = "",
    plan_revision: int | None = None,
    as_json: bool = False,
) -> int:
    res = coordination.seal_work_unit(
        repo_root,
        goal_id=goal_id,
        task_id=task_id,
        owner=owner,
        lease_epoch=lease_epoch,
        artifact_id=artifact_id,
        artifact_digest=artifact_digest,
        verification_digest=verification_digest,
        plan_revision=plan_revision,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] seal-unit OK: {res['unit_key']} lease_epoch={res['lease_epoch']} "
                f"plan_revision={res['plan_revision']}"
            )
        else:
            print(f"[proto] seal-unit FAIL ({res.get('code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_publish_artifact(
    repo_root: Path,
    *,
    goal_id: str,
    producer_task: str,
    artifact_id: str,
    artifact_digest: str = "",
    artifact_path: str = "",
    verified_by: str = "",
    as_json: bool = False,
) -> int:
    res = coordination.publish_artifact(
        repo_root,
        goal_id=goal_id,
        producer_task=producer_task,
        artifact_id=artifact_id,
        artifact_digest=artifact_digest,
        artifact_path=artifact_path or None,
        verified_by=verified_by,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(f"[proto] publish-artifact OK: {res['key']} status=VERIFIED")
        else:
            print(f"[proto] publish-artifact FAIL ({res.get('code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_invalidate_artifact(
    repo_root: Path,
    *,
    goal_id: str,
    producer_task: str,
    artifact_id: str,
    reason: str = "",
    as_json: bool = False,
) -> int:
    goal_dir = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id)
    tasks_path = goal_dir / "TASKS.yaml"
    tasks_list = (
        _PROTO.parse_tasks_yaml(tasks_path.read_text(encoding="utf-8")).get("tasks", [])
        if tasks_path.is_file()
        else None
    )
    res = coordination.invalidate_artifact(
        repo_root,
        goal_id=goal_id,
        producer_task=producer_task,
        artifact_id=artifact_id,
        reason=reason,
        tasks=tasks_list,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] invalidate-artifact OK: {res['key']} "
                f"frozen_units={res['frozen_units']} frozen_leases={res['frozen_leases']}"
            )
        else:
            print(f"[proto] invalidate-artifact FAIL ({res.get('code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_plan_revision(
    repo_root: Path,
    *,
    goal_id: str,
    reason: str,
    expected_revision: int | None = None,
    as_json: bool = False,
) -> int:
    res = coordination.bump_plan_revision(
        repo_root,
        goal_id=goal_id,
        reason=reason,
        expected_revision=expected_revision,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] plan-revision OK: goal={res['goal_id']} "
                f"revision={res['previous_revision']}->{res['plan_revision']} "
                f"flagged_leases={res['flagged_leases']}"
            )
        else:
            print(f"[proto] plan-revision FAIL ({res.get('code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def _parse_csv_items(raw: str) -> list[str]:
    return [item.strip() for item in str(raw or "").split(",") if item.strip()]

def cmd_integrate_unit(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    owner: str,
    lease_epoch: int | None = None,
    tx_id: str = "",
    base_digest: str = "",
    current_digest: str = "",
    worktree: str = "",
    remote: str = "",
    branch: str = "",
    worker_commit: str = "",
    product_changed_files_raw: str = "",
    contract_changed_files_raw: str = "",
    shared_contracts_raw: str = "",
    sibling_changed_files_raw: str = "",
    sibling_shared_contracts_raw: str = "",
    max_cas_retries: int = 2,
    expected_fencing_token: int | None = None,
    plan_revision: int | None = None,
    degradation_threshold: int = 2,
    cas_contention: bool = False,
    scope_paths_raw: str = "",
    shared_contract_paths_raw: str = "",
    base_scoped_digest: str = "",
    current_scoped_digest: str = "",
    verified_base_sha: str = "",
    as_json: bool = False,
) -> int:
    eff_branch = str(branch or "").strip()
    if str(remote or "").strip() and not eff_branch:
        eff_branch = str(_PROTO.load_config(repo_root).get("integration_branch") or "dev/auto-dev").strip()
    use_git_mode = bool(str(remote or "").strip() and eff_branch)
    eff_lease_epoch = lease_epoch
    if eff_lease_epoch is None:
        unit_key = f"{goal_id}/{task_id}"
        coord_local = coordination.load_coordination(repo_root)
        l_obj = (coord_local.get("leases") or {}).get(unit_key)
        if isinstance(l_obj, dict) and l_obj.get("lease_epoch") is not None:
            eff_lease_epoch = int(l_obj.get("lease_epoch") or 0)
        elif use_git_mode:
            coordination._git_run(repo_root, "fetch", "--no-tags", str(remote).strip(), f"refs/heads/{eff_branch}")
            raw_rc = coordination._git_output(repo_root, "show", f"FETCH_HEAD:{coordination.COORDINATION_REL}")
            if raw_rc.strip():
                try:
                    rc_obj = json.loads(raw_rc)
                    rl = (rc_obj.get("leases") or {}).get(unit_key)
                    if isinstance(rl, dict) and rl.get("lease_epoch") is not None:
                        eff_lease_epoch = int(rl.get("lease_epoch") or 0)
                except ValueError:
                    pass
        if eff_lease_epoch is None:
            eff_lease_epoch = 0
    eff_tx_id = str(tx_id or "").strip() or f"tx-{goal_id}-{task_id}-{eff_lease_epoch}"
    eff_scope_paths = _parse_csv_items(scope_paths_raw) if scope_paths_raw.strip() else None
    if eff_scope_paths is None and use_git_mode:
        g_dir = _PROTO._resolve_goal_dir(repo_root, goal_id=goal_id)
        t_file = g_dir / "TASKS.yaml"
        if t_file.is_file():
            t_doc = _PROTO.parse_tasks_yaml(t_file.read_text(encoding="utf-8"))
            t_item = next((t for t in t_doc.get("tasks", []) if str(t.get("id") or "") == task_id), None)
            if isinstance(t_item, dict) and t_item.get("write_scope"):
                eff_scope_paths = [str(x).strip() for x in (t_item.get("write_scope") or []) if str(x).strip()]
    res = coordination.integrate_work_unit(
        repo_root,
        goal_id=goal_id,
        task_id=task_id,
        owner=owner,
        lease_epoch=eff_lease_epoch,
        tx_id=eff_tx_id,
        base_digest=base_digest,
        current_digest=current_digest,
        worktree=worktree or None,
        remote=remote,
        branch=eff_branch,
        worker_commit=worker_commit,
        product_changed_files=_parse_csv_items(product_changed_files_raw) if product_changed_files_raw.strip() else (None if use_git_mode else []),
        contract_changed_files=_parse_csv_items(contract_changed_files_raw) if contract_changed_files_raw.strip() else (None if use_git_mode else []),
        shared_contracts=_parse_csv_items(shared_contracts_raw),
        sibling_changed_files=_parse_csv_items(sibling_changed_files_raw) if sibling_changed_files_raw.strip() else (None if use_git_mode else []),
        sibling_shared_contracts=_parse_csv_items(sibling_shared_contracts_raw),
        max_cas_retries=max_cas_retries,
        expected_fencing_token=expected_fencing_token,
        plan_revision=plan_revision,
        degradation_threshold=degradation_threshold,
        cas_contention=cas_contention,
        scope_paths=eff_scope_paths,
        shared_contract_paths=_parse_csv_items(shared_contract_paths_raw) if shared_contract_paths_raw.strip() else None,
        base_scoped_digest=base_scoped_digest,
        current_scoped_digest=current_scoped_digest,
        verified_base_sha=verified_base_sha,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] integrate-unit OK ({res.get('code')}): {res.get('unit_key')} "
                f"tx_id={res.get('tx_id')} verification_reused={res.get('verification_reused')}"
            )
        else:
            print(f"[proto] integrate-unit FAIL ({res.get('code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_confirm_tx(
    repo_root: Path,
    *,
    tx_id: str,
    goal_id: str = "",
    task_id: str = "",
    remote: str = "",
    branch: str = "",
    as_json: bool = False,
) -> int:
    res = coordination.confirm_committed_tx(
        repo_root,
        tx_id=tx_id,
        goal_id=goal_id,
        task_id=task_id,
        remote=remote,
        branch=branch,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] confirm-tx OK ({res.get('status')}): tx_id={res.get('tx_id')} "
                f"idempotent_replay={res.get('idempotent_replay')}"
            )
        else:
            print(f"[proto] confirm-tx FAIL ({res.get('error_code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_classify_conflict(
    repo_root: Path,
    *,
    product_changed_files_raw: str = "",
    contract_changed_files_raw: str = "",
    shared_contracts_raw: str = "",
    sibling_changed_files_raw: str = "",
    sibling_shared_contracts_raw: str = "",
    goal_id: str = "",
    task_id: str = "",
    owner: str = "",
    record: bool = False,
    degradation_threshold: int = 2,
    as_json: bool = False,
) -> int:
    res = coordination.classify_integration_conflict(
        unit_changed_files=_parse_csv_items(product_changed_files_raw),
        contract_changed_files=_parse_csv_items(contract_changed_files_raw),
        unit_shared_contracts=_parse_csv_items(shared_contracts_raw),
        sibling_changed_files=_parse_csv_items(sibling_changed_files_raw),
        sibling_shared_contracts=_parse_csv_items(sibling_shared_contracts_raw),
    )
    if record and res.get("is_conflict"):
        rec = coordination.record_integration_conflict(
            repo_root,
            classification=res,
            goal_id=goal_id,
            task_id=task_id,
            owner=owner,
            degradation_threshold=degradation_threshold,
        )
        res = {**res, **{k: v for k, v in rec.items() if k != "ok"}}
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if not res["is_conflict"]:
            print(f"[proto] classify-conflict OK: {res['category']}")
        else:
            print(f"[proto] classify-conflict CONFLICT ({res['category']}): {res.get('error')}")
    return 0 if not res["is_conflict"] else 1

def cmd_register_goal(
    repo_root: Path,
    *,
    goal_id: str,
    umbrella_ref: str | None = None,
    status: str = "ACTIVE",
    obligations_required_raw: str | None = None,
    obligations_accepted_raw: str | None = None,
    goal_dir: str | None = None,
    goal_commits_raw: str | None = None,
    init_dir: bool = True,
    as_json: bool = False,
) -> int:
    req_list = _parse_csv_items(obligations_required_raw) if obligations_required_raw is not None else None
    acc_list = _parse_csv_items(obligations_accepted_raw) if obligations_accepted_raw is not None else None
    commits_list = _parse_csv_items(goal_commits_raw) if goal_commits_raw is not None else None
    res = coordination.register_goal(
        repo_root,
        goal_id=goal_id,
        umbrella_ref=umbrella_ref,
        status=status,
        obligations_required=req_list,
        obligations_accepted=acc_list,
        goal_dir=goal_dir,
        goal_commits=commits_list,
        init_dir=init_dir,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] register-goal OK: goal={res['goal_id']} status={res['status']} "
                f"umbrella_ref={res.get('umbrella_ref') or '-'}"
            )
        else:
            print(f"[proto] register-goal FAIL ({res.get('error_code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_next_multigoal(
    repo_root: Path,
    *,
    umbrella_ref: str | None = None,
    capabilities: set[str] | None = None,
    as_json: bool = False,
) -> int:
    res = coordination.decide_next_multigoal(
        repo_root,
        umbrella_ref=umbrella_ref,
        capabilities=capabilities,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"[proto] next-multigoal decision={res.get('decision')} "
            f"goal={res.get('goal_id', '-')} task={res.get('task_id', '-')} "
            f"mode={res.get('mode', '-')} {res.get('reason', '')}"
        )
    return 0 if res.get("ok") and res.get("decision") != "ERROR" else 1

def cmd_check_umbrella(
    repo_root: Path,
    *,
    umbrella_ref: str,
    candidate_sha: str = "",
    as_json: bool = False,
) -> int:
    res = coordination.evaluate_umbrella_acceptance(
        repo_root,
        umbrella_ref=umbrella_ref,
        candidate_sha=candidate_sha,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] check-umbrella OK: umbrella={res['umbrella_ref']} "
                f"members={res['member_goals']} candidate_sha={res.get('candidate_sha', '')}"
            )
        else:
            print(f"[proto] check-umbrella FAIL ({res.get('error_code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_record_umbrella_acceptance(
    repo_root: Path,
    *,
    umbrella_ref: str,
    candidate_sha: str,
    verified_by: str = "",
    notes: str = "",
    as_json: bool = False,
) -> int:
    res = coordination.record_umbrella_acceptance(
        repo_root,
        umbrella_ref=umbrella_ref,
        candidate_sha=candidate_sha,
        integrated_candidate_accepted=True,
        verified_by=verified_by,
        notes=notes,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] record-umbrella-acceptance OK: umbrella={res['umbrella_ref']} "
                f"candidate_sha={res['candidate_sha']}"
            )
        else:
            print(f"[proto] record-umbrella-acceptance FAIL ({res.get('error_code')}): {res.get('error')}")
    return 0 if res["ok"] else 1

def cmd_check_release_gate(
    repo_root: Path,
    *,
    target_goals_raw: str,
    branch_goals_raw: str = "",
    candidate_sha: str = "",
    candidate_reverified: bool = False,
    extract_clean_branch: str = "",
    base_ref: str = "main",
    as_json: bool = False,
) -> int:
    target_goals = _parse_csv_items(target_goals_raw)
    if str(extract_clean_branch or "").strip():
        res = coordination.prepare_clean_release_candidate(
            repo_root,
            target_goals=target_goals,
            base_ref=str(base_ref or "main").strip(),
            candidate_branch=str(extract_clean_branch).strip(),
        )
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            if res["ok"]:
                print(
                    f"[proto] check-release-gate EXTRACT OK: branch={res['candidate_branch']} "
                    f"candidate_sha={res['candidate_sha']} excluded={res.get('excluded_goals', [])}"
                )
            else:
                print(
                    f"[proto] check-release-gate EXTRACT FAIL ({res.get('error_code')}): "
                    f"{res.get('error')}"
                )
        return 0 if res["ok"] else 1

    branch_goals = _parse_csv_items(branch_goals_raw) if branch_goals_raw.strip() else None
    res = coordination.check_release_piggyback(
        repo_root,
        target_goals=target_goals,
        branch_goals=branch_goals,
        candidate_sha=candidate_sha,
        candidate_reverified=candidate_reverified,
    )
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["ok"]:
            print(
                f"[proto] check-release-gate OK: target_goals={res['target_goals']} "
                f"release_allowed={res['release_allowed']}"
            )
        else:
            print(
                f"[proto] check-release-gate FAIL ({res.get('error_code')}): "
                f"{res.get('error')}"
            )
    return 0 if res["ok"] else 1


def run_deterministic_release_closure(
    repo_root: Path,
    *,
    mode: str,
    release_config: dict[str, Any] | None = None,
    goal_id: str | None = None,
    fetch: bool = True,
    apply: bool = False,
    integrate_bare_fn: Any = None,
    integrate_gitea_fn: Any = None,
    complete_release_fn: Any = None,
) -> tuple[int, dict[str, Any]]:
    """Run deterministic RELEASE_OR_RECOVER closure steps (integrate-bare, integrate-gitea, complete-release)."""
    norm_mode = str(mode or "").strip().lower().replace("_", "-")
    cfg = release_config if isinstance(release_config, dict) else {}
    steps: list[dict[str, Any]] = []

    if norm_mode not in {"integrate-bare", "integrate-gitea", "complete-release"}:
        return 1, {
            "ok": False,
            "mode": norm_mode,
            "steps": steps,
            "error": f"Unsupported deterministic release mode: {mode!r}",
        }

    def _run_step(name: str, fn: Any, **kwargs: Any) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = int(fn(repo_root, **kwargs))
        out = buf.getvalue().strip()
        steps.append({"step": name, "exit_code": code, "output": out})
        return code, out

    if not apply:
        planned = (
            ["complete-release"]
            if norm_mode == "complete-release"
            else [norm_mode, "complete-release"]
        )
        return 0, {"ok": True, "mode": norm_mode, "dry_run": True, "planned_steps": planned, "steps": steps}

    merge_sha = str(cfg.get("merge_sha") or "").strip()
    if norm_mode == "integrate-bare":
        bare_repo = cfg.get("bare_repo")
        if not bare_repo:
            return 1, {"ok": False, "mode": norm_mode, "steps": steps, "error": "Missing release_config.bare_repo"}
        ib_fn = integrate_bare_fn or cmd_integrate_bare
        ib_rc, ib_out = _run_step(
            "integrate-bare",
            ib_fn,
            bare_repo=bare_repo,
            source_ref=str(cfg.get("source_ref") or "refs/heads/dev/auto-dev"),
            target_branch=str(cfg.get("target_branch") or "main"),
            expected_old_sha=str(cfg.get("expected_old_sha") or ""),
            as_json=True,
        )
        if ib_rc != 0:
            return ib_rc, {"ok": False, "mode": norm_mode, "steps": steps, "error": ib_out or "integrate-bare failed"}
        if not merge_sha and ib_out:
            try:
                parsed = json.loads(ib_out)
                if isinstance(parsed, dict) and parsed.get("confirmed_sha"):
                    merge_sha = str(parsed["confirmed_sha"]).strip()
            except ValueError:
                pass
    elif norm_mode == "integrate-gitea":
        required = ("url", "repo", "pr_number", "head_sha")
        missing = [k for k in required if not cfg.get(k)]
        if missing:
            return 1, {
                "ok": False,
                "mode": norm_mode,
                "steps": steps,
                "error": f"Missing release_config field(s): {', '.join(missing)}",
            }
        ig_fn = integrate_gitea_fn or cmd_integrate_gitea
        ig_rc, ig_out = _run_step(
            "integrate-gitea",
            ig_fn,
            url=str(cfg["url"]),
            repo=str(cfg["repo"]),
            pr_number=int(cfg["pr_number"]),
            head_sha=str(cfg["head_sha"]),
            status_context=str(cfg.get("status_context") or "forge/protocol-gate"),
            as_json=True,
        )
        if ig_rc != 0:
            return ig_rc, {"ok": False, "mode": norm_mode, "steps": steps, "error": ig_out or "integrate-gitea failed"}
        if not merge_sha:
            merge_sha = str(cfg.get("head_sha") or "").strip()

    cr_fn = complete_release_fn or cmd_complete_release
    cr_rc, cr_out = _run_step(
        "complete-release",
        cr_fn,
        goal_id=goal_id,
        merge_sha=merge_sha,
        fetch=bool(cfg.get("fetch", fetch)),
        as_json=True,
    )
    if cr_rc != 0:
        return cr_rc, {"ok": False, "mode": norm_mode, "steps": steps, "error": cr_out or "complete-release failed"}
    return 0, {"ok": True, "mode": norm_mode, "merge_sha": merge_sha, "steps": steps}

