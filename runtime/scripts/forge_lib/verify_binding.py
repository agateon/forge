"""Full W531 verification input-binding helpers (verify cmd, input/scope digests, candidate, goal revision)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

try:
    from . import coordination, coordination_digest
except ImportError:  # pragma: no cover - standalone sibling loading
    import importlib.util as _importlib_util

    def _load_sibling(_name: str):
        _p = Path(__file__).resolve().with_name(f"{_name}.py")
        _spec = _importlib_util.spec_from_file_location(f"forge_lib_{_name}", _p)
        if _spec is None or _spec.loader is None:
            raise ImportError(f"Unable to load {_name} from {_p}")
        _mod = _importlib_util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod

    coordination = _load_sibling("coordination")
    coordination_digest = _load_sibling("coordination_digest")

_REQUIRED_BINDING_KEYS = (
    "verify_cmd",
    "verify_cmd_digest",
    "verification_input_digest",
    "scope_digest",
    "scope_paths",
    "candidate_sha",
    "claimed_goal_revision",
)
_REQUIRED_REUSE_KEYS = _REQUIRED_BINDING_KEYS


def _trusted_execution_sources() -> frozenset[str]:
    try:
        from . import auto_exec as _auto_exec

        sources = getattr(_auto_exec, "TRUSTED_VERIFY_EXECUTION_SOURCES", None)
        if sources:
            return frozenset(str(item) for item in sources)
    except Exception:
        pass
    return frozenset({"proto.run-verify", "ci.trusted"})


def _provenance_errors(receipt: dict[str, Any], *, goal_id: str, task_id: str) -> list[str]:
    errors: list[str] = []
    if type(receipt.get("schema_version")) is not int or receipt.get("schema_version") != 1:
        errors.append(
            f"verify-proof: receipt must be a schema_version 1 JSON object (got {receipt.get('schema_version')!r})"
        )
    exec_source = receipt.get("execution_source")
    trusted = _trusted_execution_sources()
    if not isinstance(exec_source, str) or exec_source not in trusted:
        errors.append(
            f"verify-proof: untrusted or missing execution_source {exec_source!r} "
            f"(must be one of {sorted(trusted)})"
        )
    rec_goal = str(receipt.get("goal_id") or "").strip()
    if not rec_goal:
        errors.append("verify-proof: missing or empty goal_id in receipt")
    elif goal_id and rec_goal != str(goal_id).strip():
        errors.append(f"verify-proof: receipt goal_id {rec_goal!r} != {str(goal_id).strip()!r}")
    rec_task = str(receipt.get("task_id") or "").strip()
    if not rec_task:
        errors.append("verify-proof: missing or empty task_id in receipt")
    elif task_id and rec_task != str(task_id).strip():
        errors.append(f"verify-proof: receipt task_id {rec_task!r} != {str(task_id).strip()!r}")
    return errors


def _binding_field_present(receipt: dict[str, Any], key: str) -> bool:
    if key == "verification_input_digest":
        return bool(str(receipt.get("verification_input_digest") or receipt.get("input_digest") or "").strip())
    if key == "scope_paths":
        return isinstance(receipt.get("scope_paths"), list)
    if key == "claimed_goal_revision":
        raw = receipt.get("claimed_goal_revision")
        return raw is not None and raw != ""
    return bool(str(receipt.get(key) or "").strip())

_BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico",
    ".pdf", ".zip", ".gz", ".tar", ".whl", ".pyc", ".so", ".dll", ".exe",
})


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_json(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _normalize_bytes(data: bytes, path: str) -> bytes:
    normalizer = getattr(coordination_digest, "normalize_lf_bytes", None)
    if callable(normalizer):
        try:
            return normalizer(data, path=path)
        except Exception:
            pass
    if Path(path).suffix.lower() in _BINARY_EXTENSIONS or b"\x00" in data:
        return data
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _git_stdout(repo_root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _explicit_ref_name(ref: str) -> str:
    raw = str(ref or "").strip()
    if raw and raw.upper() not in {"WORKTREE", "AUTO"}:
        return raw
    return ""


def _head_candidate(repo_root: Path, ref: str = "") -> tuple[str, str]:
    explicit_name = _explicit_ref_name(ref)
    target = explicit_name if explicit_name else "HEAD"
    sha = _git_stdout(repo_root, "rev-parse", "--verify", f"{target}^{{commit}}")
    sha = sha if len(sha) == 40 else ""
    return sha, (sha if explicit_name else "")


def _excluded_prefixes(repo_root: Path) -> tuple[str, ...]:
    prefixes = [".agents", ".tmp"]
    cfg_path = repo_root / ".agents" / "config.json"
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                paths_cfg = raw.get("paths")
                custom = (
                    (paths_cfg.get("local_tmp_dir") if isinstance(paths_cfg, dict) else None)
                    or raw.get("local_tmp_dir")
                )
                if isinstance(custom, str):
                    norm = custom.strip().replace("\\", "/").strip("/")
                    if norm and norm not in prefixes and norm not in {".", ".git"} and ".." not in norm.split("/"):
                        prefixes.append(norm)
        except (OSError, ValueError):
            pass
    return tuple(prefixes)


def _strip_dot_slash(path: str) -> str:
    norm = str(path or "").replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _is_excluded(path: str, prefixes: tuple[str, ...]) -> bool:
    norm = _strip_dot_slash(path)
    return any(norm == p or norm.startswith(p + "/") for p in prefixes)


def _file_hashes(repo_root: Path, ref_sha: str) -> dict[str, str]:
    prefixes = _excluded_prefixes(repo_root)
    out: dict[str, str] = {}
    if ref_sha:
        ls = subprocess.run(
            ["git", "ls-tree", "-r", "-z", ref_sha],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if ls.returncode != 0:
            return out
        entries: list[tuple[str, str]] = []
        for raw in ls.stdout.split(b"\0"):
            if not raw or b"\t" not in raw:
                continue
            meta_raw, path_raw = raw.split(b"\t", 1)
            meta = meta_raw.decode("ascii", errors="replace").split(" ")
            if len(meta) != 3 or meta[1] != "blob":
                continue
            rel = os.fsdecode(path_raw)
            if _is_excluded(rel, prefixes):
                continue
            entries.append((rel, meta[2]))
        entries.sort(key=lambda item: item[0])
        if not entries:
            return out
        batch_in = ("\n".join(sha for _, sha in entries) + "\n").encode("ascii")
        cat = subprocess.run(
            ["git", "cat-file", "--batch"],
            cwd=repo_root,
            input=batch_in,
            capture_output=True,
            check=False,
        )
        if cat.returncode != 0:
            return out
        buf = cat.stdout
        pos = 0
        for rel, _ in entries:
            nl = buf.find(b"\n", pos)
            if nl == -1:
                break
            header = buf[pos:nl].decode("ascii", errors="replace").split(" ")
            pos = nl + 1
            if len(header) != 3 or header[1] == "missing":
                break
            size = int(header[2])
            content = buf[pos : pos + size]
            pos += size + 1
            out[rel] = hashlib.sha256(_normalize_bytes(content, rel)).hexdigest()
        return out

    paths: set[str] = set()
    for args in (("ls-files", "-z"), ("ls-files", "--others", "--exclude-standard", "-z")):
        proc = subprocess.run(["git", *args], cwd=repo_root, capture_output=True, check=False)
        if proc.returncode == 0:
            for raw in proc.stdout.split(b"\0"):
                if raw:
                    rel = os.fsdecode(raw).replace("\\", "/")
                    if not _is_excluded(rel, prefixes):
                        paths.add(rel)
    for rel in sorted(paths):
        fp = repo_root / rel
        if not fp.is_file() or fp.is_symlink():
            continue
        try:
            out[rel] = hashlib.sha256(_normalize_bytes(fp.read_bytes(), rel)).hexdigest()
        except OSError:
            continue
    return out


def _scope_matches(path: str, pattern: str) -> bool:
    import re

    norm = _strip_dot_slash(path)
    pat = _strip_dot_slash(pattern)
    if not pat:
        return False
    if pat.endswith("/"):
        return norm == pat.rstrip("/") or norm.startswith(pat)
    if "*" not in pat and "?" not in pat and norm.startswith(pat + "/"):
        return True
    i = 0
    rx = ["^"]
    while i < len(pat):
        if pat[i : i + 3] == "**/":
            rx.append("(?:.*/)?")
            i += 3
        elif pat[i : i + 2] == "**":
            rx.append(".*")
            i += 2
        elif pat[i] == "*":
            rx.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            rx.append("[^/]")
            i += 1
        else:
            rx.append(re.escape(pat[i]))
            i += 1
    rx.append("$")
    return bool(re.compile("".join(rx)).match(norm))


def _controller_digest(repo_root: Path) -> str:
    base = repo_root / ".agents"
    entries: list[str] = []
    candidates = [
        base / "PROTOCOL.md",
        base / "RELEASE-ACCEPTANCE.md",
        base / "controller-version.json",
    ]
    scripts_dir = base / "scripts"
    if scripts_dir.is_dir():
        candidates.extend(sorted(p for p in scripts_dir.rglob("*") if p.is_file() and "__pycache__" not in p.parts))
    for path in candidates:
        if not path.is_file():
            continue
        rel = path.relative_to(repo_root).as_posix()
        entries.append(f"{rel}:{hashlib.sha256(path.read_bytes()).hexdigest()}")
    if not entries:
        return "controller-none"
    return _sha256_text("\n".join(entries))


def _read_goal_doc(repo_root: Path, ref_sha: str, goal_dir_rel: str, filename: str) -> str:
    if ref_sha:
        proc = subprocess.run(
            ["git", "show", f"{ref_sha}:{goal_dir_rel}/{filename}"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0:
            return proc.stdout.decode("utf-8", errors="replace")
        return ""
    path = repo_root / goal_dir_rel / filename
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _ref_has_path(repo_root: Path, ref_sha: str, rel: str) -> bool:
    if not ref_sha:
        return False
    proc = subprocess.run(
        ["git", "cat-file", "-e", f"{ref_sha}:{rel}"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def _resolve_goal_rel_for_binding(repo_root: Path, goal_id: str, ref_sha: str = "") -> str:
    gid = str(goal_id or "").strip()
    if gid:
        unified = f".agents/goals/{gid}"
        if ref_sha:
            if _ref_has_path(repo_root, ref_sha, f"{unified}/TASKS.yaml") or _ref_has_path(repo_root, ref_sha, f"{unified}/GOAL.md"):
                return unified
            if _ref_has_path(repo_root, ref_sha, ".agents/current/TASKS.yaml"):
                return ".agents/current"
        elif (repo_root / ".agents" / "goals" / gid).is_dir():
            return unified
    return ".agents/current"


def _read_binding_json_snapshot(
    repo_root: Path,
    rel_path: str,
    ref_sha: str = "",
) -> dict[str, Any] | None:
    rel = str(rel_path or "").replace("\\", "/").strip().strip("/")
    if not rel:
        return None
    if ref_sha:
        proc = subprocess.run(
            ["git", "show", f"{ref_sha}:{rel}"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0:
            return None
        text = proc.stdout.decode("utf-8", errors="replace")
    else:
        path = repo_root / rel
        if path.is_symlink() or not path.is_file():
            return None
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _current_goal_revision(repo_root: Path, goal_id: str, ref_sha: str = "") -> int:
    gid = str(goal_id or "").strip()
    if not gid:
        return 1
    rev = 1
    coord = _read_binding_json_snapshot(repo_root, ".agents/coordination.json", ref_sha)
    if isinstance(coord, dict):
        entry = (coord.get("active_goals") or {}).get(gid)
        if isinstance(entry, dict):
            try:
                rev = max(rev, int(entry.get("goal_revision", 1) or 1))
            except (TypeError, ValueError):
                pass
    intent = _read_binding_json_snapshot(
        repo_root,
        f".agents/goals/{gid}/INTENT.json",
        ref_sha,
    )
    if isinstance(intent, dict):
        try:
            rev = max(rev, int(intent.get("goal_revision", 1) or 1))
        except (TypeError, ValueError):
            pass
    return rev


def _scope_paths(task_obj: dict[str, Any] | None) -> list[str]:
    raw = (task_obj or {}).get("write_scope") or []
    out: list[str] = []
    for item in raw:
        path = str(item).replace("\\", "/").strip().strip("/")
        if path and path not in out:
            out.append(path)
    return sorted(out)


def _empty_scope_digest(verify_cmd: str, goal_id: str) -> str:
    return _sha256_text(json.dumps({"verify_cmd": verify_cmd, "goal_id": goal_id, "scope": []}, sort_keys=True))


def compute_verification_binding(
    repo_root: Path,
    *,
    goal_id: str,
    task_id: str,
    verify_cmd: str,
    task_obj: dict[str, Any] | None,
    env_fingerprint: str = "",
    ref: str = "",
) -> dict[str, Any]:
    """Compute the complete W531 input binding via the canonical repo digest mechanism.

    Reuses ``coordination_digest.compute_repo_verification_input_digest`` for the
    six-tuple product/config/controller/obligation/env digest as well as the scoped
    digest, so worktree execution and committed candidate refs are directly
    comparable and the receipt is reproducible from its recorded tuple.
    """
    scope = _scope_paths(task_obj)
    explicit_name = _explicit_ref_name(ref)
    candidate_sha, explicit_ref = _head_candidate(repo_root, ref)
    if explicit_name and not candidate_sha:
        raise ValueError(f"explicit ref {explicit_name!r} cannot be resolved to a commit")
    shared = list(getattr(coordination_digest, "DEFAULT_SHARED_CONTRACT_PATHS", ()))
    try:
        w531 = coordination_digest.compute_repo_verification_input_digest(
            repo_root,
            goal_id=goal_id,
            task_id=task_id,
            env_fingerprint=str(env_fingerprint or ""),
            dep_digests=[],
            ref=explicit_ref,
            scope_paths=scope,
            shared_contract_paths=shared,
        )
    except Exception:
        w531 = {}
    input_digest = str(w531.get("verification_input_digest") or "")
    scope_digest = str(w531.get("scoped_digest") or "")
    return {
        "verify_cmd": str(verify_cmd or "").strip(),
        "verify_cmd_digest": _sha256_text(str(verify_cmd or "").strip()),
        "verification_input_digest": input_digest,
        "input_digest": input_digest,
        "scope_digest": scope_digest,
        "scope_paths": scope,
        "product_tree_digest": str(w531.get("product_tree_digest") or ""),
        "build_test_config_digest": str(w531.get("build_test_config_digest") or ""),
        "trusted_controller_sha": str(w531.get("trusted_controller_sha") or ""),
        "obligation_and_contract_digest": str(w531.get("obligation_and_contract_digest") or ""),
        "dep_digests": w531.get("dep_digests", []),
        "scoped_product_tree_digest": str(w531.get("scoped_product_tree_digest") or ""),
        "shared_contract_paths": w531.get("shared_contract_paths", shared),
        "candidate_sha": candidate_sha,
        "claimed_goal_revision": _current_goal_revision(repo_root, goal_id, explicit_ref),
        "env_fingerprint": str(env_fingerprint or ""),
    }


def attach_binding_fields(receipt: dict[str, Any], binding: dict[str, Any]) -> None:
    for key in (
        "env_fingerprint",
        "verify_cmd_digest",
        "verification_input_digest",
        "input_digest",
        "scope_digest",
        "scope_paths",
        "product_tree_digest",
        "build_test_config_digest",
        "trusted_controller_sha",
        "obligation_and_contract_digest",
        "dep_digests",
        "scoped_product_tree_digest",
        "shared_contract_paths",
        "candidate_sha",
        "claimed_goal_revision",
    ):
        if key in binding and binding[key] not in (None, ""):
            receipt[key] = binding[key]
        elif key in binding and key in ("dep_digests", "scope_paths"):
            receipt[key] = binding[key]


def _receipt_digest(receipt: dict[str, Any]) -> str:
    canonical = json.dumps(
        {k: v for k, v in receipt.items() if k != "receipt_sha256"},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _receipt_integrity_errors(receipt: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    exit_code = receipt.get("exit_code")
    if type(exit_code) is not int or exit_code != 0:
        errors.append(f"verify-proof: verification receipt did not pass (exit_code={exit_code!r})")
    rec_sha = receipt.get("receipt_sha256")
    if not isinstance(rec_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", rec_sha):
        errors.append("verify-proof: missing or invalid receipt_sha256 integrity field")
    elif rec_sha != _receipt_digest(receipt):
        errors.append(
            "verify-proof: tampered receipt_sha256 integrity mismatch "
            f"(recorded {rec_sha[:12]} != computed {_receipt_digest(receipt)[:12]})"
        )
    return errors


def _canonical_tuple_errors(
    receipt: dict[str, Any],
    binding: dict[str, Any],
    recorded_input: str,
) -> list[str]:
    errors: list[str] = []
    recorded_prod = str(receipt.get("product_tree_digest") or "").strip()
    recorded_build = str(receipt.get("build_test_config_digest") or "").strip()
    recorded_obl = str(receipt.get("obligation_and_contract_digest") or "").strip()
    recorded_ctrl = str(receipt.get("trusted_controller_sha") or "").strip()
    missing: list[str] = []
    if not recorded_prod:
        missing.append("product_tree_digest")
    if not recorded_build:
        missing.append("build_test_config_digest")
    if not recorded_obl:
        missing.append("obligation_and_contract_digest")
    if not recorded_ctrl:
        missing.append("trusted_controller_sha")
    if not recorded_input:
        missing.append("verification_input_digest")
    if "env_fingerprint" not in receipt or not isinstance(receipt.get("env_fingerprint"), str):
        missing.append("env_fingerprint")
    if "dep_digests" not in receipt:
        missing.append("dep_digests")
    if missing:
        errors.append(
            "verify-proof: incomplete canonical W531 tuple binding (missing "
            + ", ".join(missing)
            + ")"
        )
        return errors
    recorded_env = str(receipt.get("env_fingerprint") or "").strip()
    try:
        recomputed = coordination_digest.compute_verification_input_digest(
            product_tree_digest=recorded_prod,
            build_test_config_digest=recorded_build,
            trusted_controller_sha=recorded_ctrl,
            obligation_and_contract_digest=recorded_obl,
            dep_digests=receipt.get("dep_digests") or [],
            env_fingerprint=recorded_env,
        )
    except Exception as exc:
        errors.append(f"verify-proof: unable to recompute canonical W531 tuple digest ({exc})")
        return errors
    if recomputed != recorded_input:
        errors.append(
            "verify-proof: verification_input_digest is not reproducible from the canonical W531 tuple "
            f"(recorded {recorded_input[:12]} != recomputed {recomputed[:12]})"
        )
    return errors


def _candidate_is_current_or_ancestor(
    repo_root: Path,
    candidate_sha: str,
    current_head: str,
    *,
    allow_descendant: bool = False,
) -> bool:
    """Require the receipt candidate to equal the current candidate or be its ancestor.

    A descendant of the referenced candidate is not a valid binding by default:
    verification recorded against a future commit is not bound to the current
    candidate. Callers that explicitly validate a post-candidate release/meta receipt
    (where the receipt head is a governance-only descendant) may opt in via
    ``allow_descendant`` while still requiring the product-tree digest to match.
    """
    if not candidate_sha or len(candidate_sha) != 40 or any(c not in "0123456789abcdef" for c in candidate_sha):
        return False
    if not current_head:
        return False
    if candidate_sha == current_head:
        return True
    proc = subprocess.run(
        ["git", "merge-base", "--is-ancestor", candidate_sha, current_head],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if proc.returncode == 0:
        return True
    if allow_descendant:
        desc = subprocess.run(
            ["git", "merge-base", "--is-ancestor", current_head, candidate_sha],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        return desc.returncode == 0
    return False


def validate_receipt_binding(
    repo_root: Path,
    receipt: dict[str, Any],
    *,
    goal_id: str,
    task_id: str,
    task_obj: dict[str, Any] | None,
    verify_cmd: str,
    env_fingerprint: str = "",
    candidate_ref: str = "",
    ref: str = "",
    check_digest: bool = True,
    allow_descendant_candidate: bool = False,
) -> list[str]:
    errors: list[str] = _provenance_errors(receipt, goal_id=goal_id, task_id=task_id)
    errors.extend(_receipt_integrity_errors(receipt))
    missing = [key for key in _REQUIRED_BINDING_KEYS if not _binding_field_present(receipt, key)]
    if missing:
        errors.append(
            "verify-proof: incomplete W531 input binding "
            "(verify_cmd, verify_cmd_digest, input/scope digests, scope_paths, candidate_sha, claimed_goal_revision): "
            "missing " + ", ".join(missing)
        )

    for label, raw_ref in (("ref", ref), ("candidate_ref", candidate_ref)):
        explicit_name = _explicit_ref_name(raw_ref)
        if explicit_name and not _git_stdout(
            repo_root, "rev-parse", "--verify", f"{explicit_name}^{{commit}}"
        ):
            errors.append(
                f"verify-proof: explicit {label} {explicit_name!r} cannot be resolved to a commit"
            )
    try:
        binding = compute_verification_binding(
            repo_root,
            goal_id=goal_id,
            task_id=task_id,
            verify_cmd=verify_cmd,
            task_obj=task_obj,
            env_fingerprint=env_fingerprint,
            ref=ref,
        )
    except ValueError as exc:
        errors.append(f"verify-proof: unable to compute W531 verification binding ({exc})")
        return errors
    if check_digest and not binding.get("verification_input_digest"):
        errors.append("verify-proof: unable to compute canonical W531 verification_input_digest binding")
    recorded_cmd = str(receipt.get("verify_cmd") or "").strip()
    if recorded_cmd != str(verify_cmd or "").strip():
        errors.append(
            f"verify-proof: verify_cmd binding mismatch (got {recorded_cmd!r}, expected {str(verify_cmd or '').strip()!r})"
        )
    recorded_cmd_digest = str(receipt.get("verify_cmd_digest") or "").strip()
    if recorded_cmd_digest and recorded_cmd_digest != binding["verify_cmd_digest"]:
        errors.append(
            f"verify-proof: stale verify_cmd_digest in receipt (recorded {recorded_cmd_digest[:12]} != {binding['verify_cmd_digest'][:12]})"
        )
    recorded_input = str(receipt.get("verification_input_digest") or receipt.get("input_digest") or "").strip()
    if check_digest and recorded_input and binding["verification_input_digest"] and recorded_input != binding["verification_input_digest"]:
        errors.append(
            "verify-proof: stale verification_input_digest binding "
            f"(recorded {recorded_input[:12]} != current {binding['verification_input_digest'][:12]})"
        )
    recorded_scope = str(receipt.get("scope_digest") or "").strip()
    if check_digest and recorded_scope and recorded_scope != binding["scope_digest"]:
        errors.append(
            f"verify-proof: stale scope_digest binding (recorded {recorded_scope[:12]} != current {binding['scope_digest'][:12]})"
        )
    recorded_scope_paths = receipt.get("scope_paths")
    if isinstance(recorded_scope_paths, list):
        recorded_norm = sorted(str(p).replace("\\", "/").strip().strip("/") for p in recorded_scope_paths if str(p).strip())
        if check_digest and recorded_norm != binding["scope_paths"]:
            errors.append(
                f"verify-proof: scope_paths binding mismatch (receipt={recorded_norm} current={binding['scope_paths']})"
            )
    elif "scope_paths" not in missing:
        errors.append(f"verify-proof: invalid scope_paths binding {recorded_scope_paths!r}")
    recorded_prod = str(receipt.get("product_tree_digest") or "").strip()
    if check_digest and recorded_prod and binding["product_tree_digest"] and recorded_prod != binding["product_tree_digest"]:
        errors.append(
            "verify-proof: stale product_tree_digest binding "
            f"(recorded {recorded_prod[:12]} != current {binding['product_tree_digest'][:12]})"
        )
    recorded_ctrl = str(receipt.get("trusted_controller_sha") or "").strip()
    if check_digest and recorded_ctrl and binding["trusted_controller_sha"] and recorded_ctrl != binding["trusted_controller_sha"]:
        errors.append(
            "verify-proof: stale trusted_controller_sha binding "
            f"(recorded {recorded_ctrl[:12]} != current {binding['trusted_controller_sha'][:12]})"
        )
    if check_digest:
        errors.extend(_canonical_tuple_errors(receipt, binding, recorded_input))
    recorded_rev = receipt.get("claimed_goal_revision")
    if recorded_rev is not None and recorded_rev != "":
        if isinstance(recorded_rev, bool) or not isinstance(recorded_rev, int):
            errors.append(f"verify-proof: invalid claimed_goal_revision binding {recorded_rev!r}")
        elif recorded_rev != binding["claimed_goal_revision"]:
            errors.append(
                f"verify-proof: stale claimed_goal_revision binding in receipt "
                f"(recorded {recorded_rev} != current {binding['claimed_goal_revision']})"
            )
    candidate = str(receipt.get("candidate_sha") or "").strip()
    if candidate:
        if not _candidate_is_current_or_ancestor(
            repo_root,
            candidate,
            binding["candidate_sha"],
            allow_descendant=allow_descendant_candidate,
        ):
            errors.append(
                f"verify-proof: stale or unbound candidate_sha in receipt "
                f"(candidate {candidate[:12]} is not current/ancestor of {binding['candidate_sha'][:12] or 'HEAD'})"
            )
    if candidate_ref:
        current_candidate = _git_stdout(repo_root, "rev-parse", "--verify", f"{candidate_ref}^{{commit}}")
        if current_candidate and candidate and candidate != current_candidate:
            if not _candidate_is_current_or_ancestor(
                repo_root,
                candidate,
                current_candidate,
                allow_descendant=allow_descendant_candidate,
            ):
                errors.append(
                    f"verify-proof: candidate_sha {candidate[:12]} is not bound to candidate {current_candidate[:12]}"
                )
    return errors


def reuse_binding_errors(
    repo_root: Path,
    prev_receipt: dict[str, Any],
    *,
    goal_id: str,
    task_id: str,
    task_obj: dict[str, Any] | None,
    verify_cmd: str,
    env_fingerprint: str = "",
) -> list[str]:
    errors: list[str] = _provenance_errors(prev_receipt, goal_id=goal_id, task_id=task_id)
    errors.extend(_receipt_integrity_errors(prev_receipt))
    for key in _REQUIRED_REUSE_KEYS:
        if not _binding_field_present(prev_receipt, key):
            errors.append(f"reuse binding missing {key}")
    binding = compute_verification_binding(
        repo_root,
        goal_id=goal_id,
        task_id=task_id,
        verify_cmd=verify_cmd,
        task_obj=task_obj,
        env_fingerprint=env_fingerprint,
    )
    recorded_cmd = str(prev_receipt.get("verify_cmd") or "").strip()
    if recorded_cmd != binding["verify_cmd"]:
        errors.append("reuse binding verify_cmd mismatch")
    recorded_input = str(prev_receipt.get("verification_input_digest") or prev_receipt.get("input_digest") or "").strip()
    if not binding["verification_input_digest"] or recorded_input != binding["verification_input_digest"]:
        errors.append("reuse binding verification_input_digest mismatch")
    if str(prev_receipt.get("scope_digest") or "").strip() != binding["scope_digest"]:
        errors.append("reuse binding scope_digest mismatch")
    recorded_paths = prev_receipt.get("scope_paths")
    if not isinstance(recorded_paths, list):
        if "scope_paths" not in [key for key in _REQUIRED_REUSE_KEYS if not _binding_field_present(prev_receipt, key)]:
            errors.append("reuse binding scope_paths invalid")
    else:
        norm = sorted(str(p).replace("\\", "/").strip().strip("/") for p in recorded_paths if str(p).strip())
        if norm != binding["scope_paths"]:
            errors.append("reuse binding scope_paths mismatch")
    if prev_receipt.get("claimed_goal_revision") != binding["claimed_goal_revision"]:
        errors.append("reuse binding claimed_goal_revision stale")
    candidate = str(prev_receipt.get("candidate_sha") or "").strip()
    if not _candidate_is_current_or_ancestor(repo_root, candidate, binding["candidate_sha"]):
        errors.append("reuse binding candidate_sha not bound to current candidate")
    recorded_cmd_digest = str(prev_receipt.get("verify_cmd_digest") or "").strip()
    if recorded_cmd_digest != binding["verify_cmd_digest"]:
        errors.append("reuse binding verify_cmd_digest mismatch")
    errors.extend(_canonical_tuple_errors(prev_receipt, binding, recorded_input))
    return errors


__all__ = [
    "attach_binding_fields",
    "compute_verification_binding",
    "reuse_binding_errors",
    "validate_receipt_binding",
]
