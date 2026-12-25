#!/usr/bin/env sh
# Install or upgrade Agateon Forge runtime assets into a host repository using
# staged atomic replacement, automatic rollback on failure, immutable SHA
# resolution, air-gapped offline bundle support, and .agents/forge-install.json identity tracking.
set -eu

TARGET_DIR=""
SOURCE_DIR=""
WITH_CI=0
WITH_AUTO_PR=0
REQUIRE_SHA=0
OFFLINE=0
EXPECTED_SHA=""
EXPECTED_MANIFEST_SHA256=""
REF_EXPLICIT=0
if [ "${FORGE_REF+x}" = "x" ] && [ -n "${FORGE_REF}" ]; then
  REF_EXPLICIT=1
fi
if [ "${FORGE_OFFLINE:-0}" = "1" ] || [ "${FORGE_OFFLINE:-}" = "true" ]; then
  OFFLINE=1
fi
FORGE_REF="${FORGE_REF:-main}"
FORGE_GIT_URL="${FORGE_GIT_URL:-https://github.com/agateon/forge.git}"
FORGE_RAW_BASE="${FORGE_RAW_BASE:-https://raw.githubusercontent.com/agateon/forge}"

while [ $# -gt 0 ]; do
  case "$1" in
    --with-ci) WITH_CI=1; shift ;;
    --with-auto-pr) WITH_CI=1; WITH_AUTO_PR=1; shift ;;
    --require-sha) REQUIRE_SHA=1; shift ;;
    --offline) OFFLINE=1; shift ;;
    --expected-sha)
      if [ $# -lt 2 ] || [ -z "$2" ]; then
        echo "ERROR: --expected-sha requires a 40-character commit SHA" >&2
        exit 2
      fi
      EXPECTED_SHA="$2"
      REQUIRE_SHA=1
      shift 2
      ;;
    --expected-manifest-sha256)
      if [ $# -lt 2 ] || [ -z "$2" ]; then
        echo "ERROR: --expected-manifest-sha256 requires a 64-character SHA-256 hex digest" >&2
        exit 2
      fi
      EXPECTED_MANIFEST_SHA256="$2"
      shift 2
      ;;
    --source-dir)
      if [ $# -lt 2 ] || [ -z "$2" ]; then
        echo "ERROR: --source-dir requires a local Forge directory path" >&2
        exit 2
      fi
      SOURCE_DIR="$2"
      shift 2
      ;;
    --repo-url)
      if [ $# -lt 2 ] || [ -z "$2" ]; then
        echo "ERROR: --repo-url requires a Git repository URL" >&2
        exit 2
      fi
      FORGE_GIT_URL="$2"
      shift 2
      ;;
    --ref)
      if [ $# -lt 2 ] || [ -z "$2" ]; then
        echo "ERROR: --ref requires a branch, tag, or commit SHA" >&2
        exit 2
      fi
      FORGE_REF="$2"
      REF_EXPLICIT=1
      shift 2
      ;;
    -h|--help)
      echo "Usage: sh install.sh [TARGET_DIR] [--source-dir <path>] [--offline] [--ref <branch|tag|sha>] [--require-sha] [--expected-sha <sha40>] [--expected-manifest-sha256 <sha256>] [--repo-url <git-url>] [--with-ci] [--with-auto-pr]"
      echo "Env:   FORGE_REF=<branch|tag|sha> FORGE_OFFLINE=1"
      exit 0
      ;;
    -*)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
    *)
      if [ -z "$TARGET_DIR" ]; then
        TARGET_DIR="$1"
      else
        echo "Unexpected argument: $1" >&2
        exit 2
      fi
      shift
      ;;
  esac
done

TARGET_DIR="${TARGET_DIR:-.}"
if [ ! -d "$TARGET_DIR" ]; then
  echo "ERROR: Target directory does not exist: $TARGET_DIR" >&2
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "ERROR: python3 is required to install Agateon Forge." >&2
  exit 1
fi

FORGE_ROOT=""
if [ -n "$SOURCE_DIR" ]; then
  if [ ! -d "$SOURCE_DIR" ]; then
    echo "ERROR: Source directory does not exist: $SOURCE_DIR" >&2
    exit 1
  fi
  FORGE_ROOT="$(CDPATH= cd -- "$SOURCE_DIR" && pwd)"
elif [ "$OFFLINE" -eq 0 ] && [ -f "${0:-}" ]; then
  SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
  CANDIDATE_ROOT="$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)"
  if [ -f "$CANDIDATE_ROOT/runtime/manifest.json" ] && [ -f "$CANDIDATE_ROOT/templates/install.sh" ]; then
    FORGE_ROOT="$CANDIDATE_ROOT"
  fi
fi

if [ "$OFFLINE" -eq 1 ] && [ -z "$FORGE_ROOT" ]; then
  echo "[forge:install] ERROR: OFFLINE_SOURCE_REQUIRED: --offline requires --source-dir <local-checkout-or-bundle>; public network fallback is disabled." >&2
  exit 1
fi

TARGET_ABS="$(CDPATH= cd -- "$TARGET_DIR" && pwd)"

export FORGE_INSTALL_TARGET_DIR="$TARGET_ABS"
export FORGE_INSTALL_SOURCE_DIR="$FORGE_ROOT"
export FORGE_INSTALL_REF="$FORGE_REF"
export FORGE_INSTALL_REF_EXPLICIT="$REF_EXPLICIT"
export FORGE_INSTALL_WITH_CI="$WITH_CI"
export FORGE_INSTALL_WITH_AUTO_PR="$WITH_AUTO_PR"
export FORGE_INSTALL_REQUIRE_SHA="$REQUIRE_SHA"
export FORGE_INSTALL_OFFLINE="$OFFLINE"
export FORGE_INSTALL_EXPECTED_SHA="$EXPECTED_SHA"
export FORGE_INSTALL_EXPECTED_MANIFEST_SHA256="$EXPECTED_MANIFEST_SHA256"
export FORGE_INSTALL_GIT_URL="$FORGE_GIT_URL"
export FORGE_INSTALL_RAW_BASE="$FORGE_RAW_BASE"

python3 - <<'PYEOF'
from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HEX40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_rel(rel: str, label: str) -> str:
    if not rel or rel.startswith("/") or rel.startswith("\\"):
        raise ValueError(f"Unsafe absolute path in manifest ({label}): {rel!r}")
    parts = Path(rel).parts
    if any(p in ("..", "") for p in parts):
        raise ValueError(f"Unsafe traversal path in manifest ({label}): {rel!r}")
    return Path(rel).as_posix()


def _git_cmd(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
    )


def _git_cmd_bytes(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[bytes]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
    )


def _is_git_repo_root(source_root: Path) -> bool:
    """Return True ONLY if source_root itself is the Git repository toplevel (closes .tmp/ parent-.git leak)."""
    in_git = _git_cmd(["rev-parse", "--is-inside-work-tree"], cwd=source_root)
    if in_git.returncode != 0 or in_git.stdout.strip() != "true":
        return False
    top = _git_cmd(["rev-parse", "--show-toplevel"], cwd=source_root)
    if top.returncode != 0 or not top.stdout.strip():
        return False
    try:
        return Path(top.stdout.strip()).resolve() == source_root.resolve()
    except OSError:
        return False


def _resolve_local_provenance(
    source_root: Path, requested_ref: str, ref_explicit: bool, require_sha: bool, expected_sha: str = ""
) -> tuple[str | None, str, str, bool, bool]:
    """Resolve local checkout or offline bundle commit SHA, ref, provenance, dirty status, and is_git_source."""
    bundle_meta_path = source_root / "bundle-meta.json"
    if not _is_git_repo_root(source_root):
        if bundle_meta_path.is_file():
            meta = json.loads(bundle_meta_path.read_text(encoding="utf-8"))
            bundle_sha = str(meta.get("commit_sha") or "").strip().lower()
            bundle_ref = str(meta.get("ref") or meta.get("version") or "offline-bundle").strip()
            if require_sha and not HEX40_RE.match(bundle_sha):
                raise RuntimeError(
                    f"--require-sha set, but offline bundle-meta.json lacks valid 40-char commit_sha: {source_root}"
                )
            if expected_sha and bundle_sha != expected_sha.lower():
                raise RuntimeError(
                    f"SHA_MISMATCH: offline bundle commit_sha ({bundle_sha or 'none'}) != --expected-sha ({expected_sha.lower()})"
                )
            if ref_explicit and requested_ref not in (bundle_ref, bundle_sha):
                raise RuntimeError(
                    f"Requested --ref {requested_ref!r} does not match offline bundle ref {bundle_ref!r}"
                )
            return (bundle_sha or None), bundle_ref, f"offline-bundle:{source_root}", False, False
        if ref_explicit:
            raise RuntimeError(
                f"Cannot verify requested --ref {requested_ref!r} against non-git local directory: {source_root}"
            )
        if require_sha:
            raise RuntimeError(
                f"--require-sha set, but local source directory is not a Git repository or signed bundle: {source_root}"
            )
        return None, "local-unversioned", f"local:{source_root}", False, False

    head_res = _git_cmd(["rev-parse", "HEAD"], cwd=source_root)
    if head_res.returncode != 0 or not HEX40_RE.match(head_res.stdout.strip()):
        if require_sha:
            raise RuntimeError(f"--require-sha set, but could not resolve HEAD SHA in {source_root}")
        return None, "local-unversioned", f"local:{source_root}", False, True

    head_sha = head_res.stdout.strip().lower()
    if expected_sha and head_sha != expected_sha.lower():
        raise RuntimeError(
            f"SHA_MISMATCH: local checkout HEAD ({head_sha}) != --expected-sha ({expected_sha.lower()})"
        )
    if ref_explicit:
        ref_res = _git_cmd(["rev-parse", "--verify", f"{requested_ref}^{{commit}}"], cwd=source_root)
        if ref_res.returncode != 0:
            raise RuntimeError(
                f"Requested --ref {requested_ref!r} does not resolve to a commit in local checkout {source_root}."
            )
        target_sha = ref_res.stdout.strip().lower()
        if target_sha != head_sha:
            raise RuntimeError(
                f"Local checkout HEAD ({head_sha[:12]}) does not match requested --ref {requested_ref!r} "
                f"({target_sha[:12]}). Checkout {requested_ref!r} or install from remote."
            )
        resolved_ref = requested_ref
    else:
        tag_res = _git_cmd(["describe", "--tags", "--exact-match", "HEAD"], cwd=source_root)
        if tag_res.returncode == 0 and tag_res.stdout.strip():
            resolved_ref = tag_res.stdout.strip()
        else:
            br_res = _git_cmd(["symbolic-ref", "--short", "HEAD"], cwd=source_root)
            resolved_ref = br_res.stdout.strip() if br_res.returncode == 0 and br_res.stdout.strip() else head_sha

    dirty_res = _git_cmd(["status", "--porcelain"], cwd=source_root)
    is_dirty = bool(dirty_res.stdout.strip()) if dirty_res.returncode == 0 else False
    return head_sha, resolved_ref, f"local:{source_root}", is_dirty, True


def _resolve_remote_sha(git_url: str, ref: str, require_sha: bool) -> tuple[str | None, str]:
    """Resolve a remote ref to an immutable 40-char commit SHA when possible."""
    if HEX40_RE.match(ref):
        sha = ref.lower()
        return sha, sha

    if git_url and shutil.which("git"):
        ls = _git_cmd(
            [
                "ls-remote",
                git_url,
                f"refs/tags/{ref}^{{}}",
                f"refs/tags/{ref}",
                f"refs/heads/{ref}",
            ]
        )
        if ls.returncode == 0 and ls.stdout.strip():
            by_ref: dict[str, str] = {}
            for line in ls.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 2 and HEX40_RE.match(parts[0]):
                    by_ref[parts[1]] = parts[0].lower()
            for candidate in (f"refs/tags/{ref}^{{}}", f"refs/tags/{ref}", f"refs/heads/{ref}"):
                if candidate in by_ref:
                    sha = by_ref[candidate]
                    return sha, sha

    if require_sha:
        raise RuntimeError(
            f"--require-sha set, but could not resolve ref {ref!r} to an immutable commit SHA from {git_url}"
        )
    return None, ref


def _fetch_file(
    rel_src: str,
    dst_path: Path,
    source_root: Path | None,
    raw_base: str,
    fetch_ref: str,
    optional: bool = False,
    offline: bool = False,
) -> bool:
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if source_root is not None:
        src_path = source_root / rel_src
        if not src_path.is_file():
            if optional:
                return False
            raise FileNotFoundError(f"Missing required source asset: {src_path}")
        shutil.copy2(src_path, dst_path)
        return True

    if offline:
        raise RuntimeError("OFFLINE_MODE_VIOLATION: Attempted remote network fetch while --offline is active.")

    url = f"{raw_base.rstrip('/')}/{fetch_ref}/{rel_src}"
    res = subprocess.run(["curl", "-fsSL", url, "-o", str(dst_path)], capture_output=True, text=True)
    if res.returncode != 0:
        if optional:
            if dst_path.exists():
                dst_path.unlink()
            return False
        raise RuntimeError(f"Failed to download {url}: {res.stderr.strip()}")
    return True


def _validate_manifest(manifest: dict) -> None:
    if manifest.get("schema_version") != 1:
        raise ValueError(f"Unsupported runtime/manifest.json schema_version: {manifest.get('schema_version')!r}")
    runtime_assets = manifest.get("runtime_assets")
    if not isinstance(runtime_assets, list) or not runtime_assets:
        raise ValueError("runtime/manifest.json must declare a non-empty runtime_assets list")
    for item in runtime_assets:
        src = _safe_rel(str(item.get("src", "")), "runtime_assets.src")
        dst = _safe_rel(str(item.get("dst", "")), "runtime_assets.dst")
        if not src.startswith("runtime/"):
            raise ValueError(f"Host asset boundary violation: runtime_assets src must start with runtime/: {src}")
        if not dst.startswith(".agents/"):
            raise ValueError(f"Host asset boundary violation: runtime_assets dst must start with .agents/: {dst}")
        if (
            dst.startswith(".agents/current/")
            or dst.startswith(".agents/archive/")
            or dst.startswith(".agents/goals/")
            or dst == ".agents/coordination.json"
        ):
            raise ValueError(f"Host state protection violation: runtime_assets cannot target {dst}")
    for item in manifest.get("init_templates", []):
        src = _safe_rel(str(item.get("src", "")), "init_templates.src")
        _safe_rel(str(item.get("dst", "")), "init_templates.dst")
        if not src.startswith("templates/"):
            raise ValueError(f"Host asset boundary violation: init_templates src must start with templates/: {src}")
    opt = manifest.get("optional_ci_templates", {})
    for group in ("with_ci", "with_auto_pr"):
        for item in opt.get(group, []):
            src = _safe_rel(str(item.get("src", "")), f"optional_ci_templates.{group}.src")
            _safe_rel(str(item.get("dst", "")), f"optional_ci_templates.{group}.dst")
            if not src.startswith("templates/"):
                raise ValueError(f"Host asset boundary violation: {group} src must start with templates/: {src}")


def _verify_trusted_source_identity(
    *,
    source_root: Path | None,
    is_git_source: bool,
    expected_sha: str,
    expected_manifest_sha256: str,
    manifest: dict,
    manifest_staged: Path,
    manifest_sha256: str,
    stage_files_dir: Path,
) -> None:
    """Verify source bytes against an out-of-band trusted root before touching target_dir.

    Closes DIRTY_SOURCE_ACCEPTED:
    - Git source with --expected-sha: verifies runtime/manifest.json and every runtime_assets file
      byte-for-byte against `git show <expected_sha>:<src>`, rejecting dirty/tampered working trees
      with SOURCE_IDENTITY_REJECTED.
    - Non-Git offline bundle with --expected-manifest-sha256 (or bundle-meta.json asset_sha256):
      verifies the bundle manifest digest against --expected-manifest-sha256 and verifies every
      runtime asset against authenticated asset_sha256, rejecting tampering with
      UNTRUSTED_OR_TAMPERED_MANIFEST / SOURCE_IDENTITY_REJECTED.
    """
    if source_root is not None and is_git_source:
        if expected_manifest_sha256 and manifest_sha256 != expected_manifest_sha256:
            raise RuntimeError(
                f"UNTRUSTED_OR_TAMPERED_MANIFEST: runtime/manifest.json sha256 ({manifest_sha256}) "
                f"!= --expected-manifest-sha256 ({expected_manifest_sha256})"
            )
        if expected_sha:
            git_manifest = _git_cmd_bytes(["show", f"{expected_sha}:runtime/manifest.json"], cwd=source_root)
            if git_manifest.returncode != 0 or git_manifest.stdout != manifest_staged.read_bytes():
                raise RuntimeError(
                    f"SOURCE_IDENTITY_REJECTED: working tree runtime/manifest.json differs from "
                    f"trusted Git tree {expected_sha}"
                )
            for item in manifest["runtime_assets"]:
                src = _safe_rel(item["src"], "runtime_assets.src")
                dst = _safe_rel(item["dst"], "runtime_assets.dst")
                git_asset = _git_cmd_bytes(["show", f"{expected_sha}:{src}"], cwd=source_root)
                staged_bytes = (stage_files_dir / dst).read_bytes()
                if git_asset.returncode != 0 or git_asset.stdout != staged_bytes:
                    raise RuntimeError(
                        f"SOURCE_IDENTITY_REJECTED: working tree asset {src} differs from "
                        f"trusted Git tree {expected_sha}"
                    )
        return

    if source_root is not None and not is_git_source:
        bundle_meta_path = source_root / "bundle-meta.json"
        if expected_manifest_sha256:
            if not bundle_meta_path.is_file():
                raise RuntimeError(
                    f"UNTRUSTED_OR_TAMPERED_MANIFEST: --expected-manifest-sha256 requires "
                    f"bundle-meta.json in offline bundle {source_root}"
                )
            meta_bytes = bundle_meta_path.read_bytes()
            actual_meta_sha256 = hashlib.sha256(meta_bytes).hexdigest()
            meta = json.loads(meta_bytes.decode("utf-8"))
            asset_digests = meta.get("asset_sha256")
            if not isinstance(asset_digests, dict) or not asset_digests:
                raise RuntimeError(
                    f"UNTRUSTED_OR_TAMPERED_MANIFEST: bundle-meta.json missing non-empty asset_sha256 "
                    f"in offline bundle {source_root}"
                )
            meta_bound = actual_meta_sha256 == expected_manifest_sha256
            manifest_binds_meta = (
                manifest_sha256 == expected_manifest_sha256
                and str(manifest.get("bundle_meta_sha256") or "").strip().lower() == actual_meta_sha256
            )
            if not (meta_bound or manifest_binds_meta):
                raise RuntimeError(
                    f"UNTRUSTED_OR_TAMPERED_MANIFEST: offline bundle manifest digest mismatch "
                    f"(bundle-meta.json={actual_meta_sha256}, runtime/manifest.json={manifest_sha256}, "
                    f"expected={expected_manifest_sha256})"
                )
            pinned_manifest_sha = str(
                meta.get("manifest_sha256") or asset_digests.get("runtime/manifest.json") or ""
            ).strip().lower()
            if pinned_manifest_sha and pinned_manifest_sha != manifest_sha256:
                raise RuntimeError(
                    f"UNTRUSTED_OR_TAMPERED_MANIFEST: runtime/manifest.json sha256 ({manifest_sha256}) "
                    f"!= bundle-meta.json expected ({pinned_manifest_sha})"
                )
            for item in manifest["runtime_assets"]:
                src = _safe_rel(item["src"], "runtime_assets.src")
                dst = _safe_rel(item["dst"], "runtime_assets.dst")
                expected_asset_sha = str(asset_digests.get(src) or "").strip().lower()
                if not HEX64_RE.match(expected_asset_sha):
                    raise RuntimeError(
                        f"SOURCE_IDENTITY_REJECTED: offline bundle-meta.json missing valid sha256 for {src}"
                    )
                actual_asset_sha = _sha256(stage_files_dir / dst)
                if actual_asset_sha != expected_asset_sha:
                    raise RuntimeError(
                        f"SOURCE_IDENTITY_REJECTED: tampered offline asset {src} "
                        f"(actual={actual_asset_sha}, expected={expected_asset_sha})"
                    )
            return

        if bundle_meta_path.is_file():
            meta = json.loads(bundle_meta_path.read_text(encoding="utf-8"))
            asset_digests = meta.get("asset_sha256")
            if isinstance(asset_digests, dict) and asset_digests:
                pinned_manifest_sha = str(
                    meta.get("manifest_sha256") or asset_digests.get("runtime/manifest.json") or ""
                ).strip().lower()
                if pinned_manifest_sha and pinned_manifest_sha != manifest_sha256:
                    raise RuntimeError(
                        f"UNTRUSTED_OR_TAMPERED_MANIFEST: runtime/manifest.json sha256 ({manifest_sha256}) "
                        f"!= bundle-meta.json expected ({pinned_manifest_sha})"
                    )
                for item in manifest["runtime_assets"]:
                    src = _safe_rel(item["src"], "runtime_assets.src")
                    dst = _safe_rel(item["dst"], "runtime_assets.dst")
                    if src in asset_digests:
                        expected_asset_sha = str(asset_digests[src] or "").strip().lower()
                        actual_asset_sha = _sha256(stage_files_dir / dst)
                        if actual_asset_sha != expected_asset_sha:
                            raise RuntimeError(
                                f"SOURCE_IDENTITY_REJECTED: tampered offline asset {src} "
                                f"(actual={actual_asset_sha}, expected={expected_asset_sha})"
                            )
        return

    if expected_manifest_sha256 and manifest_sha256 != expected_manifest_sha256:
        raise RuntimeError(
            f"UNTRUSTED_OR_TAMPERED_MANIFEST: remote runtime/manifest.json sha256 ({manifest_sha256}) "
            f"!= --expected-manifest-sha256 ({expected_manifest_sha256})"
        )


FORGE_POINTER_BEGIN = "<!-- FORGE:BEGIN -->"
FORGE_POINTER_END = "<!-- FORGE:END -->"
POINTER_MERGE_TARGETS = {"AGENTS.md", "CLAUDE.md"}


def _build_pointer_block(template_text: str) -> str:
    body = template_text.strip()
    return f"{FORGE_POINTER_BEGIN}\n{body}\n{FORGE_POINTER_END}\n"


def _merge_forge_pointer_block(existing_text: str, template_text: str) -> str:
    """Non-destructively merge or update the delimited Forge pointer block in AGENTS.md / CLAUDE.md."""
    block = _build_pointer_block(template_text)
    begin_idx = existing_text.find(FORGE_POINTER_BEGIN)
    end_idx = existing_text.find(FORGE_POINTER_END)
    if begin_idx != -1 and end_idx != -1 and begin_idx < end_idx:
        after_end = end_idx + len(FORGE_POINTER_END)
        if after_end < len(existing_text) and existing_text[after_end] == "\n":
            after_end += 1
        return existing_text[:begin_idx] + block + existing_text[after_end:]
    if (
        "proto.py project-decide" in existing_text
        or ".agents/skills/autodev-protocol/SKILL.md" in existing_text
    ):
        return existing_text
    if not existing_text.strip():
        return block
    sep = "\n\n" if not existing_text.endswith("\n\n") else ""
    if existing_text.endswith("\n") and sep == "\n\n":
        sep = "\n"
    return existing_text + sep + block


def _remove_empty_parents(path: Path, stop_at: Path) -> None:
    cur = path.parent
    while cur != stop_at and stop_at in cur.parents:
        try:
            cur.rmdir()
        except OSError:
            break
        cur = cur.parent


def main() -> int:
    target_dir = Path(os.environ["FORGE_INSTALL_TARGET_DIR"]).resolve()
    source_dir_raw = os.environ.get("FORGE_INSTALL_SOURCE_DIR", "").strip()
    source_root = Path(source_dir_raw).resolve() if source_dir_raw else None
    requested_ref = os.environ["FORGE_INSTALL_REF"]
    ref_explicit = os.environ["FORGE_INSTALL_REF_EXPLICIT"] == "1"
    with_ci = os.environ["FORGE_INSTALL_WITH_CI"] == "1"
    with_auto_pr = os.environ["FORGE_INSTALL_WITH_AUTO_PR"] == "1"
    require_sha = os.environ["FORGE_INSTALL_REQUIRE_SHA"] == "1"
    offline = os.environ.get("FORGE_INSTALL_OFFLINE", "0") == "1"
    expected_sha = os.environ.get("FORGE_INSTALL_EXPECTED_SHA", "").strip().lower()
    if expected_sha and not HEX40_RE.match(expected_sha):
        raise ValueError(f"--expected-sha must be a 40-char hex SHA, got: {expected_sha!r}")
    expected_manifest_sha256 = os.environ.get("FORGE_INSTALL_EXPECTED_MANIFEST_SHA256", "").strip().lower()
    if expected_manifest_sha256 and not HEX64_RE.match(expected_manifest_sha256):
        raise ValueError(
            f"--expected-manifest-sha256 must be a 64-char hex SHA-256, got: {expected_manifest_sha256!r}"
        )
    git_url = os.environ.get("FORGE_INSTALL_GIT_URL", "")
    raw_base = os.environ.get("FORGE_INSTALL_RAW_BASE", "https://raw.githubusercontent.com/agateon/forge")
    fail_after_swaps_raw = os.environ.get("FORGE_INSTALL_FAIL_AFTER_N_SWAPS", "").strip()
    fail_after_swaps = int(fail_after_swaps_raw) if fail_after_swaps_raw else None

    if offline and source_root is None:
        raise RuntimeError(
            "OFFLINE_SOURCE_REQUIRED: --offline requires --source-dir; public network fallback is disabled."
        )

    is_git_source = False
    if source_root is not None:
        commit_sha, source_ref, source_origin, source_dirty, is_git_source = _resolve_local_provenance(
            source_root, requested_ref, ref_explicit, require_sha, expected_sha=expected_sha
        )
        fetch_ref = commit_sha or source_ref
        mode_label = "offline local source" if offline else "local checkout"
        print(
            f"[forge:install] Installing from {mode_label}: {source_root} "
            f"(source: runtime/, ref: {source_ref}, sha: {commit_sha or 'unversioned'})"
        )
    else:
        commit_sha, fetch_ref = _resolve_remote_sha(git_url, requested_ref, require_sha)
        if expected_sha and (commit_sha or "").lower() != expected_sha:
            raise RuntimeError(
                f"SHA_MISMATCH: resolved remote commit ({commit_sha or 'none'}) != --expected-sha ({expected_sha})"
            )
        source_ref = requested_ref
        source_origin = f"remote:{raw_base.rstrip('/')}"
        source_dirty = False
        sha_note = f", resolved_sha: {commit_sha}" if commit_sha else ""
        print(
            f"[forge:install] Downloading Forge runtime assets from remote "
            f"(agateon/forge@{requested_ref}{sha_note})..."
        )

    stage_root = Path(tempfile.mkdtemp(prefix=".forge-install-stage-", dir=str(target_dir)))
    stage_files_dir = stage_root / "files"
    backup_dir = stage_root / "backup"
    stage_files_dir.mkdir()
    backup_dir.mkdir()

    try:
        # Phase 1: Stage manifest, VERSION, and all required assets
        manifest_staged = stage_root / "manifest.json"
        _fetch_file("runtime/manifest.json", manifest_staged, source_root, raw_base, fetch_ref, offline=offline)
        manifest = json.loads(manifest_staged.read_text(encoding="utf-8"))
        _validate_manifest(manifest)
        manifest_sha256 = _sha256(manifest_staged)

        version_staged = stage_root / "VERSION"
        if _fetch_file("VERSION", version_staged, source_root, raw_base, fetch_ref, optional=True, offline=offline):
            installed_version = version_staged.read_text(encoding="utf-8").strip() or source_ref
        else:
            installed_version = source_ref

        # Plan staged operations: (rel_dst, overwrite, executable, is_runtime_asset)
        planned: list[tuple[str, bool, bool, bool]] = []
        for item in manifest["runtime_assets"]:
            src = _safe_rel(item["src"], "runtime_assets.src")
            dst = _safe_rel(item["dst"], "runtime_assets.dst")
            executable = bool(item.get("executable", False))
            _fetch_file(src, stage_files_dir / dst, source_root, raw_base, fetch_ref, offline=offline)
            planned.append((dst, True, executable, True))

        _verify_trusted_source_identity(
            source_root=source_root,
            is_git_source=is_git_source,
            expected_sha=expected_sha,
            expected_manifest_sha256=expected_manifest_sha256,
            manifest=manifest,
            manifest_staged=manifest_staged,
            manifest_sha256=manifest_sha256,
            stage_files_dir=stage_files_dir,
        )

        is_v05_unified_host = (target_dir / ".agents/coordination.json").exists() or (
            target_dir / ".agents/goals"
        ).is_dir()
        is_legacy_v04_host = (target_dir / ".agents/lock.json").exists() or (
            target_dir / ".agents/current"
        ).is_dir()
        init_unified_fresh = (not is_v05_unified_host) and (not is_legacy_v04_host)

        for item in manifest.get("init_templates", []):
            src = _safe_rel(item["src"], "init_templates.src")
            dst = _safe_rel(item["dst"], "init_templates.dst")
            target_path = target_dir / dst
            if dst in POINTER_MERGE_TARGETS:
                tpl_stage = stage_root / "pointer_templates" / dst
                _fetch_file(src, tpl_stage, source_root, raw_base, fetch_ref, offline=offline)
                tpl_text = tpl_stage.read_text(encoding="utf-8")
                staged_dst = stage_files_dir / dst
                staged_dst.parent.mkdir(parents=True, exist_ok=True)
                if target_path.exists():
                    existing_text = target_path.read_text(encoding="utf-8")
                    merged_text = _merge_forge_pointer_block(existing_text, tpl_text)
                    if merged_text != existing_text:
                        staged_dst.write_text(merged_text, encoding="utf-8")
                        planned.append((dst, True, False, False))
                else:
                    staged_dst.write_text(_build_pointer_block(tpl_text), encoding="utf-8")
                    planned.append((dst, False, False, False))
                continue
            if (is_v05_unified_host or init_unified_fresh) and dst.startswith(".agents/current/"):
                continue
            if target_path.exists():
                continue
            _fetch_file(src, stage_files_dir / dst, source_root, raw_base, fetch_ref, offline=offline)
            planned.append((dst, False, False, False))

        # Mirror autodev-protocol SKILL.md into .claude/skills/ for native Claude Code auto-discovery
        staged_skill_src = stage_files_dir / ".agents/skills/autodev-protocol/SKILL.md"
        if staged_skill_src.is_file():
            claude_skill_rel = ".claude/skills/autodev-protocol/SKILL.md"
            claude_skill_stage = stage_files_dir / claude_skill_rel
            claude_skill_stage.parent.mkdir(parents=True, exist_ok=True)
            claude_skill_stage.write_text(staged_skill_src.read_text(encoding="utf-8").replace("](../../", "](../../../.agents/"), encoding="utf-8")
            planned.append((claude_skill_rel, (target_dir / claude_skill_rel).exists(), False, False))

        # Programmatic fresh-host initialization (install != Goal init; never overwrites existing host state)
        staged_cfg_mod_path = stage_files_dir / ".agents/scripts/forge_lib/config_policy.py"
        if not (target_dir / ".agents/config.json").exists() and not (stage_files_dir / ".agents/config.json").exists():
            spec = importlib.util.spec_from_file_location("_forge_staged_config_policy", staged_cfg_mod_path)
            if spec is None or spec.loader is None:
                raise RuntimeError(f"Failed to load staged config_policy.py from {staged_cfg_mod_path}")
            cfg_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cfg_mod)
            default_cfg_json = cfg_mod.render_default_config_json(project_name=target_dir.name or "YourProject")
            staged_cfg = stage_files_dir / ".agents/config.json"
            staged_cfg.parent.mkdir(parents=True, exist_ok=True)
            staged_cfg.write_text(default_cfg_json, encoding="utf-8")
            planned.append((".agents/config.json", False, False, False))

        if init_unified_fresh:
            staged_coord_mod_path = stage_files_dir / ".agents/scripts/forge_lib/coordination.py"
            if staged_coord_mod_path.is_file():
                c_spec = importlib.util.spec_from_file_location("_forge_staged_coordination", staged_coord_mod_path)
                if c_spec is None or c_spec.loader is None:
                    raise RuntimeError(f"Failed to load staged coordination.py from {staged_coord_mod_path}")
                c_mod = importlib.util.module_from_spec(c_spec)
                c_spec.loader.exec_module(c_mod)
                coord_payload = c_mod._ensure_coord_defaults({})
            else:
                coord_payload = {
                    "schema_version": 1,
                    "max_concurrency": 1,
                    "fencing_token": 0,
                    "plan_revision": 1,
                    "plan_revisions": [],
                    "active_goals": {},
                    "leases": {},
                    "resources": {},
                    "artifacts": {},
                    "frozen_units": {},
                    "committed_tx_ids": [],
                    "committed_tx_meta": {},
                    "integration_queue": [],
                    "conflict_history": [],
                    "umbrellas": {},
                    "goal_commits": {},
                }
            unified_state_files: list[tuple[str, str]] = [
                (".agents/coordination.json", json.dumps(coord_payload, indent=2) + "\n"),
                (".agents/goals/.gitkeep", ""),
            ]
            for rel_dst, content in unified_state_files:
                if (target_dir / rel_dst).exists() or (stage_files_dir / rel_dst).exists():
                    continue
                staged_dst = stage_files_dir / rel_dst
                staged_dst.parent.mkdir(parents=True, exist_ok=True)
                staged_dst.write_text(content, encoding="utf-8")
                planned.append((rel_dst, False, False, False))
        elif is_legacy_v04_host:
            # Preserve legacy v0.4 host state (.agents/lock.json, .agents/current/, leases, progress) untouched
            ready_state_files: list[tuple[str, str]] = [
                (
                    ".agents/lock.json",
                    json.dumps(
                        {
                            "schema_version": 2,
                            "status": "halted",
                            "owner": "",
                            "task_id": "",
                            "fencing_token": 0,
                            "heartbeat_at": "",
                            "expire_at": "",
                            "summary": "Forge installed (ready — no active Goal; run proto.py init-goal when ready)",
                        },
                        indent=2,
                    )
                    + "\n",
                ),
                (
                    ".agents/current/TASKS.yaml",
                    'goal_id: ""\ntasks: []\n',
                ),
                (
                    ".agents/current/GOAL.md",
                    (
                        "# No Active Goal\n\n"
                        "Forge is installed and ready (`status: halted`).\n"
                        "Initialize a real Goal via `python3 .agents/scripts/proto.py init-goal --from-json <spec.json>` "
                        "or ask your agent to start a Goal from your request.\n"
                    ),
                ),
                (
                    ".agents/current/HANDOFF.md",
                    (
                        "# Handoff\n\n"
                        "No active Goal. Run `python3 .agents/scripts/proto.py init-goal` when ready.\n"
                    ),
                ),
                (
                    ".agents/current/PROGRESS.jsonl",
                    "",
                ),
            ]
            for rel_dst, content in ready_state_files:
                if (target_dir / rel_dst).exists() or (stage_files_dir / rel_dst).exists():
                    continue
                staged_dst = stage_files_dir / rel_dst
                staged_dst.parent.mkdir(parents=True, exist_ok=True)
                staged_dst.write_text(content, encoding="utf-8")
                planned.append((rel_dst, False, False, False))

        opt = manifest.get("optional_ci_templates", {})
        if with_ci:
            for item in opt.get("with_ci", []):
                src = _safe_rel(item["src"], "with_ci.src")
                dst = _safe_rel(item["dst"], "with_ci.dst")
                if (target_dir / dst).exists():
                    continue
                _fetch_file(src, stage_files_dir / dst, source_root, raw_base, fetch_ref, offline=offline)
                planned.append((dst, False, False, False))
        if with_auto_pr:
            for item in opt.get("with_auto_pr", []):
                src = _safe_rel(item["src"], "with_auto_pr.src")
                dst = _safe_rel(item["dst"], "with_auto_pr.dst")
                if (target_dir / dst).exists():
                    continue
                _fetch_file(src, stage_files_dir / dst, source_root, raw_base, fetch_ref, offline=offline)
                planned.append((dst, False, False, False))

        # Validate stage completeness, integrity, and syntax before touching target_dir
        runtime_digests: dict[str, str] = {}
        for dst, _overwrite, executable, is_runtime in planned:
            staged_path = stage_files_dir / dst
            if not staged_path.is_file():
                raise RuntimeError(f"Staged asset is missing: {dst}")
            if is_runtime and staged_path.stat().st_size == 0:
                raise RuntimeError(f"Staged runtime asset is empty: {dst}")
            if is_runtime:
                if dst.endswith(".py"):
                    compile(staged_path.read_text(encoding="utf-8"), dst, "exec")
                runtime_digests[dst] = _sha256(staged_path)
            if executable:
                staged_path.chmod(0o755)

        identity_rel = ".agents/forge-install.json"
        identity_payload = {
            "schema_version": 1,
            "version": installed_version,
            "commit_sha": commit_sha,
            "source_ref": source_ref,
            "source_origin": source_origin,
            "source_dirty": source_dirty,
            "offline": offline,
            "installed_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "manifest_sha256": manifest_sha256,
            "assets": runtime_digests,
        }
        identity_staged = stage_files_dir / identity_rel
        identity_staged.parent.mkdir(parents=True, exist_ok=True)
        identity_staged.write_text(json.dumps(identity_payload, indent=2) + "\n", encoding="utf-8")
        planned.append((identity_rel, True, False, False))

        controller_rel = ".agents/controller-version.json"
        controller_target = target_dir / controller_rel
        if controller_target.is_file():
            try:
                ctrl_payload = json.loads(controller_target.read_text(encoding="utf-8"))
                if not isinstance(ctrl_payload, dict):
                    ctrl_payload = {"schema_version": 1}
            except Exception:
                ctrl_payload = {"schema_version": 1}
            ctrl_payload["schema_version"] = int(ctrl_payload.get("schema_version", 1) or 1)
            ctrl_payload["controller_version"] = installed_version
            if commit_sha and HEX40_RE.match(commit_sha):
                ctrl_payload["controller_sha"] = commit_sha
            elif not HEX40_RE.match(str(ctrl_payload.get("controller_sha", ""))):
                ctrl_payload["controller_sha"] = "0" * 40
            ctrl_payload.setdefault("controller_source_prefix", "runtime/")
            resolved_ctrl_ref = (
                source_ref
                if source_ref and source_ref not in {"local", "HEAD"}
                else f"v{installed_version}"
            )
            ctrl_payload["controller_ref"] = resolved_ctrl_ref
            ctrl_payload["notes"] = (
                f"Controlled promotion to Forge v{installed_version} ({ctrl_payload['controller_sha']})."
            )
            ctrl_payload["assets"] = dict(runtime_digests)
            ctrl_payload["promoted_at"] = identity_payload["installed_at"]
            ctrl_staged = stage_files_dir / controller_rel
            ctrl_staged.parent.mkdir(parents=True, exist_ok=True)
            ctrl_staged.write_text(json.dumps(ctrl_payload, indent=2) + "\n", encoding="utf-8")
            planned.append((controller_rel, True, False, False))

        migrations_to_apply: list[tuple[str, str]] = []
        for mig in manifest.get("legacy_migrations", []):
            rem = _safe_rel(str(mig.get("remove", "")), "legacy_migrations.remove")
            rep = _safe_rel(str(mig.get("replaced_by", "")), "legacy_migrations.replaced_by")
            if (target_dir / rem).is_file():
                migrations_to_apply.append((rem, rep))

        # Phase 2: Backup existing files that will be overwritten or removed
        backed_up: list[str] = []
        created_new: list[str] = []

        for dst, _overwrite, _executable, _is_runtime in planned:
            target_path = target_dir / dst
            if target_path.exists():
                bkp_path = backup_dir / dst
                bkp_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target_path, bkp_path)
                backed_up.append(dst)

        for rem, _rep in migrations_to_apply:
            target_path = target_dir / rem
            if target_path.exists() and rem not in backed_up:
                bkp_path = backup_dir / rem
                bkp_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target_path, bkp_path)
                backed_up.append(rem)

        # Phase 3: Atomic swap with automatic rollback on any failure
        swap_count = 0
        try:
            for dst, _overwrite, _executable, _is_runtime in planned:
                staged_path = stage_files_dir / dst
                target_path = target_dir / dst
                existed = target_path.exists()
                target_path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staged_path, target_path)
                if not existed:
                    created_new.append(dst)
                swap_count += 1
                if fail_after_swaps is not None and swap_count >= fail_after_swaps:
                    raise RuntimeError(f"Injected failure after {swap_count} swaps (testing rollback)")

            for rem, rep in migrations_to_apply:
                rem_path = target_dir / rem
                if rem_path.is_file():
                    rem_path.unlink()
                    print(f"[forge:install] Migrated legacy {rem} -> {rep} (removed legacy file).")
        except Exception as swap_err:
            # Phase 4: Rollback to exact pre-install state
            for rel in created_new:
                p = target_dir / rel
                if p.exists():
                    p.unlink()
                _remove_empty_parents(p, target_dir)
            for rel in backed_up:
                bkp_path = backup_dir / rel
                if bkp_path.exists():
                    dst_path = target_dir / rel
                    dst_path.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(bkp_path, dst_path)
            raise RuntimeError(f"Swap failed ({swap_err}); rolled back to previous state.") from swap_err

        # Ensure .tmp/ is gitignored (idempotent)
        gitignore = target_dir / ".gitignore"
        if not gitignore.is_file():
            gitignore.write_text(".tmp/\n", encoding="utf-8")
        else:
            existing_lines = [ln.strip() for ln in gitignore.read_text(encoding="utf-8").splitlines()]
            if ".tmp/" not in existing_lines and ".tmp" not in existing_lines:
                with gitignore.open("a", encoding="utf-8") as fh:
                    fh.write("\n.tmp/\n")

        print(
            f"[forge:install] Done (version={installed_version}, "
            f"sha={commit_sha[:12] if commit_sha else 'unversioned'}, "
            f"offline={offline}, assets={len(runtime_digests)}). Verify with: python3 .agents/scripts/proto.py check"
        )
        return 0
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[forge:install] ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
PYEOF
