"""Console entrypoint for the ``forge`` CLI (Goals V513-C5, W525-C4, W532-C2/C3).

Provides the unified ``forge`` program binary that separates Forge program logic
from project-local data (Thin-Repo mode by default, with ``--mode vendored`` /
``forge vendor`` retained for air-gapped or bare sandboxes):

- Operational subcommands: ``proto``, ``hygiene``, ``loop``, ``connector`` (plus
  direct top-level passthrough to ``proto`` subcommands for backward compatibility).
- Knowledge & host setup: ``skill``, ``protocol``, ``setup-host``.
- Lifecycle & migration: ``install [--mode thin|vendored]``, ``init runtime``,
  ``vendor``, ``upgrade [--to VER] [--to-thin] [--dry-run]``, ``doctor``.
- Startup ``forge_version`` compatibility guard (fail-closed if local CLI is older
  than the repository's declared ``forge_version`` or has a major mismatch).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from . import __version__, get_runtime_dir, get_scripts_dir

FORGE_POINTER_BEGIN = "<!-- FORGE:BEGIN -->"
FORGE_POINTER_END = "<!-- FORGE:END -->"
HOST_ENTRYPOINT_PATHS = ("AGENTS.md", "CLAUDE.md", ".agents/PLAYBOOK.md", ".agents/config.json")

_DEFAULT_HOST_ENTRYPOINT_MD = """# Forge Autonomous Engineering Entrypoint

This repository uses **Forge** autonomous engineering (unified state under `.agents/coordination.json` and `.agents/goals/<gid>/`).

- **Single deterministic entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `python3 .agents/scripts/proto.py project-decide --json`, and execute the returned `next_action.driver_command` (or `next_action.recommended_command` / `runtime_resolution`) directly. Do **not** bypass Forge by ad-hoc planning, editing product code, or hand-maintaining task state outside a Forge Goal/lease.
- **Active workflow & intent routing**: `.agents/skills/autodev-protocol/SKILL.md`.
- **Full protocol reference**: `.agents/PROTOCOL.md` (state machine, CAS leases, independent review, release acceptance).
- **Project-local conventions**: `.agents/PLAYBOOK.md` and `.agents/config.json`.
"""

_DEFAULT_THIN_HOST_ENTRYPOINT_MD = """# Forge Autonomous Engineering Entrypoint (Thin-Repo)

This repository uses **Forge** in **Thin-Repo** mode (program lives in the installed `forge` CLI; only project data lives under `.agents/`).

- **Single deterministic entrypoint (any engineering/development goal)**: Sync `integration_branch`, run `forge project-decide --json`, and execute the returned `next_action.driver_command` (or `next_action.recommended_command` / `runtime_resolution`) directly. Do **not** bypass Forge by ad-hoc planning, editing product code, or hand-maintaining task state outside a Forge Goal/lease.
- **Control surface & diagnostics**: `forge run`, `forge status`, `forge pause` / `forge resume` / `forge revise`, and `forge doctor` (run `forge --help` for all subcommands).
- **Active workflow & intent routing**: run `forge skill` (or read your global `~/.claude/skills/autodev-protocol/SKILL.md` / `~/.codex/skills/autodev-protocol/SKILL.md` installed via `forge setup-host`).
- **Full protocol reference**: run `forge protocol` (and `forge protocol --list` for release acceptance, templates, and adapters).
- **Project-local conventions & state**: `.agents/PLAYBOOK.md`, `.agents/config.json`, `.agents/coordination.json`, and `.agents/goals/<gid>/`.
"""

_DEFAULT_PLAYBOOK_MD = """# Project Playbook

- **Tech Stack**: <fill in language / framework>
- **Test Command**: `<fill in test command>`
- **Hard Invariants**:
  - <fill in project-specific rules>
- **Workspace 3-Zone Boundary** *(will the product or a future teammate still need this in 6 months?)*:
  - **Product truth** (your existing code/test/doc layout): update long-lived assets in place; never drop per-Goal/per-Task scratch files here. If existing standalone docs or special folders trigger `forge hygiene`, whitelist them in `.agents/config.json` (`hygiene.ignore_globs` / `hygiene.standard_entrypoints`).
  - **Active Goal box** (`.agents/goals/<gid>/` & `.agents/goals/<gid>/evidence/`, with backward-compatible read support for legacy v0.4.8 layouts): keep all Goal-scoped state and sanitized evidence here (no per-task `.md`); archive intact via `forge archive`.
  - **Scratch** (`$TMPDIR` or `.tmp/`): temporary logs, probes, commit messages (`.tmp/commit_msg.txt`); never commit to Git.
"""

_WORKFLOW_GATE_REF_RE = re.compile(
    r"(agateon/forge/\.github/workflows/protocol-gate\.yml@)v?[0-9A-Za-z._-]+"
)
_WORKFLOW_FORGE_REF_RE = re.compile(
    r"(^\s*FORGE_REF:\s*)v?[0-9A-Za-z._-]+",
    re.MULTILINE,
)
_WORKFLOW_INPUT_FORGE_REF_RE = re.compile(
    r"(^\s*forge_ref:\s*)v?[0-9A-Za-z._-]+",
    re.MULTILINE,
)

_AGENTS_GITATTRIBUTES_CONTENT = """# Managed by Agateon Forge: deterministic LF line endings for evidence & state files
# Prevents core.autocrlf=true on Windows from mutating evidence SHA-256 digests.
* text=auto eol=lf
*.json text eol=lf
*.jsonl text eol=lf
*.yaml text eol=lf
*.yml text eol=lf
*.md text eol=lf
*.txt text eol=lf
*.py text eol=lf
*.sh text eol=lf
*.png binary
*.jpg binary
*.webp binary
"""


def _ensure_agents_gitattributes(target_dir: Path, *, dry_run: bool = False) -> bool:
    """Ensure project-local .agents/.gitattributes enforces LF for Forge evidence/state files."""
    ga_path = target_dir / ".agents" / ".gitattributes"
    if ga_path.is_file():
        existing = ga_path.read_text(encoding="utf-8", errors="replace")
        if "eol=lf" in existing:
            return False
    if not dry_run:
        ga_path.parent.mkdir(parents=True, exist_ok=True)
        ga_path.write_bytes(_AGENTS_GITATTRIBUTES_CONTENT.encode("utf-8"))
    return True


_MANAGED_EXTRA_FILES = (
    ".agents/forge-install.json",
    ".agents/controller-version.json",
    ".claude/skills/autodev-protocol/SKILL.md",
)

_PRUNABLE_MANAGED_DIRS = (
    ".agents/scripts/forge_lib",
    ".agents/scripts",
    ".agents/adapters",
    ".agents/skills/autodev-protocol",
    ".agents/skills",
    ".claude/skills/autodev-protocol",
    ".claude/skills",
    ".claude",
)

_PROTOCOL_TOPICS: dict[str, str] = {
    "protocol": "PROTOCOL.md",
    "release-acceptance": "RELEASE-ACCEPTANCE.md",
    "templates": "TEMPLATES.md",
    "adapters": "adapters/README.md",
    "adapters/dsh": "adapters/dsh.md",
    "adapters/local-cli": "adapters/local-cli.md",
    "adapters/connector-3d": "adapters/connector-3d.md",
    "adapters/gemini-task-sandbox": "adapters/gemini-task-sandbox.md",
}


def _has_repo_root_flag(argv: list[str]) -> bool:
    for tok in argv:
        if tok == "--repo-root" or tok.startswith("--repo-root="):
            return True
    return False


def _extract_repo_root_from_argv(argv: list[str], fallback: str | None = None) -> Path:
    """Find ``--repo-root`` anywhere in ``argv`` (or fall back to ``fallback`` / cwd)."""
    for idx, tok in enumerate(argv):
        if tok == "--repo-root" and idx + 1 < len(argv):
            return Path(argv[idx + 1]).resolve()
        if tok.startswith("--repo-root="):
            return Path(tok.split("=", 1)[1]).resolve()
    return Path(fallback or os.getcwd()).resolve()


def _extract_leading_repo_root(argv: list[str]) -> tuple[str | None, list[str]]:
    """Strip a leading ``--repo-root`` flag so subcommands work in either flag order."""
    if len(argv) >= 2 and argv[0] == "--repo-root":
        return argv[1], argv[2:]
    if argv and argv[0].startswith("--repo-root="):
        return argv[0].split("=", 1)[1], argv[1:]
    return None, list(argv)


def _safe_rel(raw: str, label: str) -> str:
    norm = raw.replace("\\", "/").strip()
    if not norm or norm.startswith("/") or ".." in norm.split("/"):
        raise ValueError(f"Unsafe relative path for {label}: {raw!r}")
    return norm


def _load_private_module(name: str, path: Path, *, with_scripts_path: bool = False) -> Any:
    scripts_str = str(get_scripts_dir())
    added_path = False
    if with_scripts_path and scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
        added_path = True

    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        if added_path and scripts_str in sys.path:
            sys.path.remove(scripts_str)
        raise ImportError(f"Unable to load spec for {path}")
    mod = importlib.util.module_from_spec(spec)
    prev_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = prev_dont_write
        if added_path and scripts_str in sys.path:
            try:
                sys.path.remove(scripts_str)
            except ValueError:
                pass


def _load_schema_compat() -> Any:
    sc_path = get_scripts_dir() / "forge_lib" / "schema_compat.py"
    return _load_private_module("_agateon_forge_schema_compat", sc_path)


def _default_coordination_payload() -> dict[str, Any]:
    return {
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


def _load_template_text(rel_path: str, fallback: str) -> str:
    """Load template text from a repo checkout if available, otherwise use the bundled default."""
    candidate = Path(__file__).resolve().parents[2] / "templates" / rel_path
    if candidate.is_file():
        return candidate.read_text(encoding="utf-8")
    return fallback


def _build_pointer_block(template_text: str) -> str:
    body = template_text.strip()
    return f"{FORGE_POINTER_BEGIN}\n{body}\n{FORGE_POINTER_END}\n"


def _merge_forge_pointer_block(
    existing_text: str,
    template_text: str,
    *,
    force_update_existing: bool = False,
    prepend_on_legacy: bool = False,
) -> str:
    """Non-destructively merge or update the delimited Forge pointer block in AGENTS.md / CLAUDE.md."""
    block = _build_pointer_block(template_text)
    begin_idx = existing_text.find(FORGE_POINTER_BEGIN)
    end_idx = existing_text.find(FORGE_POINTER_END)
    if begin_idx != -1 and end_idx != -1 and begin_idx < end_idx:
        after_end = end_idx + len(FORGE_POINTER_END)
        if after_end < len(existing_text) and existing_text[after_end] == "\n":
            after_end += 1
        return existing_text[:begin_idx] + block + existing_text[after_end:]
    has_legacy_vendored = (
        "proto.py project-decide" in existing_text
        or ".agents/skills/autodev-protocol/SKILL.md" in existing_text
    )
    has_thin_pointer = "forge project-decide" in existing_text
    if not force_update_existing and (has_legacy_vendored or has_thin_pointer):
        return existing_text
    if force_update_existing and has_thin_pointer and not has_legacy_vendored:
        return existing_text
    if not existing_text.strip():
        return block
    if prepend_on_legacy and has_legacy_vendored:
        return block + "\n" + existing_text.lstrip("\n")
    sep = "\n\n" if not existing_text.endswith("\n\n") else ""
    if existing_text.endswith("\n") and sep == "\n\n":
        sep = "\n"
    return existing_text + sep + block


def _find_active_goals_for_migration(target_dir: Path) -> list[str]:
    """Return active/in-progress Goal IDs that must be completed or archived before `--to-thin`."""
    active: list[str] = []
    coord_path = target_dir / ".agents" / "coordination.json"
    if coord_path.is_file():
        try:
            coord = json.loads(coord_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            coord = {}
        active_goals = coord.get("active_goals") if isinstance(coord, dict) else None
        if isinstance(active_goals, dict):
            for gid, meta in active_goals.items():
                status = str(meta.get("status", "")).strip().upper() if isinstance(meta, dict) else ""
                if status not in {"ARCHIVED", "COMPLETED"}:
                    active.append(str(gid))

    # Legacy v0.4.x layout (.agents/current/TASKS.yaml or active .agents/lock.json)
    legacy_tasks = target_dir / ".agents" / "current" / "TASKS.yaml"
    legacy_lock = target_dir / ".agents" / "lock.json"
    legacy_active = False
    if legacy_tasks.is_file():
        try:
            raw_tasks = legacy_tasks.read_text(encoding="utf-8", errors="replace")
            if re.search(r"^\s*status:\s*(TODO|IN_PROGRESS|IN_REVIEW|BLOCKED)\b", raw_tasks, re.MULTILINE):
                legacy_active = True
        except OSError:
            pass
    if not legacy_active and legacy_lock.is_file():
        try:
            lock_data = json.loads(legacy_lock.read_text(encoding="utf-8"))
            lock_status = str(lock_data.get("status", "")).strip().lower() if isinstance(lock_data, dict) else ""
            if lock_status not in {"", "halted", "completed"}:
                legacy_active = True
        except (OSError, json.JSONDecodeError):
            pass
    if legacy_active:
        active.append("legacy:.agents/current")
    return active


def _load_manifest() -> tuple[dict[str, Any], str]:
    runtime_dir = get_runtime_dir()
    manifest_path = runtime_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Bundled runtime manifest not found at {manifest_path}")
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    return manifest, manifest_sha256


def _render_initial_config(repo_name: str, *, install_mode: str, forge_version: str) -> str:
    cfg_mod_path = get_scripts_dir() / "forge_lib" / "config_policy.py"
    if cfg_mod_path.is_file():
        cfg_mod = _load_private_module("_agateon_forge_install_cfg", cfg_mod_path)
        return cfg_mod.render_default_config_json(
            project_name=repo_name or "YourProject",
            install_mode=install_mode,
            forge_version=forge_version,
        )
    return (
        json.dumps(
            {
                "schema_version": 1,
                "project_name": repo_name or "YourProject",
                "install_mode": install_mode,
                "forge_version": forge_version,
            },
            indent=2,
        )
        + "\n"
    )


def _init_coordination_if_absent(target_dir: Path) -> bool:
    """Initialize unified empty coordination state only when absent and not a legacy v0.4 host."""
    coord_path = target_dir / ".agents" / "coordination.json"
    is_legacy = (target_dir / ".agents" / "lock.json").exists() or (target_dir / ".agents" / "current").exists()
    if coord_path.exists() or is_legacy:
        return False
    coord_mod_path = get_scripts_dir() / "forge_lib" / "coordination.py"
    if coord_mod_path.is_file():
        coord_mod = _load_private_module(
            "_agateon_forge_install_coord", coord_mod_path, with_scripts_path=True
        )
        coord_payload = coord_mod._ensure_coord_defaults({})
    else:
        coord_payload = _default_coordination_payload()
    coord_path.parent.mkdir(parents=True, exist_ok=True)
    coord_path.write_bytes((json.dumps(coord_payload, indent=2) + "\n").encode("utf-8"))
    goals_gitkeep = target_dir / ".agents" / "goals" / ".gitkeep"
    if not goals_gitkeep.exists():
        goals_gitkeep.parent.mkdir(parents=True, exist_ok=True)
        goals_gitkeep.write_bytes(b"")
    return True


def _install_thin(repo_root: Path, *, json_out: bool = False) -> int:
    """Install Forge in Thin-Repo mode (0 scripts vendored; project data only)."""
    target_dir = repo_root.resolve()
    if not target_dir.is_dir():
        msg = f"Target repository root does not exist or is not a directory: {target_dir}"
        if json_out:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    coord_initialized = _init_coordination_if_absent(target_dir)
    _ensure_agents_gitattributes(target_dir)
    preserved_existing: list[str] = []
    config_initialized = False
    playbook_initialized = False

    # Non-destructively create or merge AGENTS.md and CLAUDE.md thin pointer blocks.
    for doc_rel in ("AGENTS.md", "CLAUDE.md"):
        doc_path = target_dir / doc_rel
        if doc_path.is_file():
            existing = doc_path.read_text(encoding="utf-8")
            merged = _merge_forge_pointer_block(existing, _DEFAULT_THIN_HOST_ENTRYPOINT_MD)
            preserved_existing.append(doc_rel)
            if merged != existing:
                doc_path.write_bytes(merged.replace("\r\n", "\n").encode("utf-8"))
        else:
            doc_path.write_bytes(
                _build_pointer_block(_DEFAULT_THIN_HOST_ENTRYPOINT_MD).replace("\r\n", "\n").encode("utf-8")
            )

    # Initialize .agents/PLAYBOOK.md only when absent.
    playbook_path = target_dir / ".agents" / "PLAYBOOK.md"
    if playbook_path.is_file():
        preserved_existing.append(".agents/PLAYBOOK.md")
    else:
        pb_tmpl = _load_template_text(".agents/PLAYBOOK.md", _DEFAULT_PLAYBOOK_MD)
        playbook_path.parent.mkdir(parents=True, exist_ok=True)
        playbook_path.write_bytes(pb_tmpl.replace("\r\n", "\n").encode("utf-8"))
        playbook_initialized = True

    # Initialize .agents/config.json only when absent (never clobber host config).
    cfg_path = target_dir / ".agents" / "config.json"
    if cfg_path.is_file():
        preserved_existing.append(".agents/config.json")
    else:
        default_cfg_json = _render_initial_config(
            target_dir.name or "YourProject",
            install_mode="thin",
            forge_version=__version__,
        )
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_bytes(default_cfg_json.replace("\r\n", "\n").encode("utf-8"))
        config_initialized = True

    next_steps = [
        "Edit .agents/PLAYBOOK.md with your tech stack and test command.",
        "Configure policy and probe capabilities: forge configure --mode single_goal --json && forge probe-capabilities --json",
        "Optional: run 'forge setup-host' once on this machine to register global agent skills (~/.claude/skills, ~/.codex/skills).",
        "Commit installed Forge project files and create your integration branch (e.g. git checkout -b dev/auto-dev && git push -u origin dev/auto-dev).",
        "Check readiness with 'forge doctor' or 'forge status --brief'.",
    ]
    receipt: dict[str, Any] = {
        "ok": True,
        "mode": "thin",
        "install_mode": "thin",
        "repo_root": str(target_dir),
        "version": __version__,
        "installed_assets_count": 0,
        "runtime_assets_count": 0,
        "config_initialized": config_initialized,
        "coordination_initialized": coord_initialized,
        "playbook_initialized": playbook_initialized,
        "host_entrypoints": list(HOST_ENTRYPOINT_PATHS),
        "preserved_existing": preserved_existing,
        "source_origin": "agateon-forge",
        "next_steps": next_steps,
    }
    if json_out:
        print(json.dumps(receipt, indent=2))
    else:
        print(
            f"[forge install] mode=thin (0 scripts vendored, v{__version__}) "
            f"initialized project data in {target_dir / '.agents'}"
        )
        print(
            f"[forge install] config_initialized={config_initialized} "
            f"playbook_initialized={playbook_initialized} "
            f"coordination_initialized={coord_initialized}"
        )
        print("[forge install] Next steps:")
        for idx, step in enumerate(next_steps, start=1):
            print(f"  {idx}. {step}")
    return 0


def _install_runtime(
    repo_root: Path,
    *,
    json_out: bool = False,
    runtime_only: bool = False,
    update_config_mode: bool = False,
) -> int:
    """Install bundled Forge runtime assets (vendored mode) into ``<repo_root>``."""
    target_dir = repo_root.resolve()
    if not target_dir.is_dir():
        msg = f"Target repository root does not exist or is not a directory: {target_dir}"
        if json_out:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    runtime_dir = get_runtime_dir()
    try:
        manifest, manifest_sha256 = _load_manifest()
    except FileNotFoundError as exc:
        if json_out:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    runtime_assets = manifest.get("runtime_assets", [])
    if not isinstance(runtime_assets, list) or not runtime_assets:
        raise ValueError("manifest.json contains no runtime_assets entries")

    runtime_digests: dict[str, str] = {}
    for item in runtime_assets:
        src_rel = _safe_rel(str(item.get("src", "")), "runtime_assets.src")
        dst_rel = _safe_rel(str(item.get("dst", "")), "runtime_assets.dst")
        if not src_rel.startswith("runtime/"):
            raise ValueError(f"runtime_assets src must start with runtime/: {src_rel}")
        if not dst_rel.startswith(".agents/"):
            raise ValueError(f"runtime_assets dst must stay under .agents/: {dst_rel}")
        if dst_rel in {".agents/config.json", ".agents/coordination.json"} or dst_rel.startswith(".agents/goals/"):
            raise ValueError(f"runtime_assets dst must not target preserved host state: {dst_rel}")

        src_path = runtime_dir / src_rel.removeprefix("runtime/")
        if not src_path.is_file():
            raise FileNotFoundError(f"Bundled runtime asset missing: {src_path}")

        data = src_path.read_bytes()
        if len(data) == 0:
            raise ValueError(f"Bundled runtime asset is empty: {src_rel}")
        if dst_rel.endswith(".py"):
            compile(data.decode("utf-8"), dst_rel, "exec")

        dst_path = target_dir / dst_rel
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        # Write raw bytes to preserve UTF-8/LF identically across Windows and POSIX.
        dst_path.write_bytes(data)
        if item.get("executable") and os.name != "nt":
            dst_path.chmod(0o755)
        runtime_digests[dst_rel] = hashlib.sha256(data).hexdigest()

    coord_initialized = _init_coordination_if_absent(target_dir)
    _ensure_agents_gitattributes(target_dir)

    installed_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    controller_rel = ".agents/controller-version.json"
    controller_payload = {
        "schema_version": 1,
        "version": __version__,
        "manifest_sha256": manifest_sha256,
        "source_origin": "agateon-forge",
        "installed_at": installed_at,
        "assets_count": len(runtime_digests),
    }
    controller_path = target_dir / controller_rel
    controller_path.parent.mkdir(parents=True, exist_ok=True)
    controller_path.write_bytes((json.dumps(controller_payload, indent=2) + "\n").encode("utf-8"))

    identity_rel = ".agents/forge-install.json"
    identity_payload = {
        "schema_version": 1,
        "version": __version__,
        "commit_sha": "",
        "source_ref": f"source:{__version__}",
        "source_origin": "agateon-forge",
        "source_dirty": False,
        "offline": True,
        "installed_at": installed_at,
        "manifest_sha256": manifest_sha256,
        "mode": "runtime_only" if runtime_only else "full",
        "assets": runtime_digests,
    }
    identity_path = target_dir / identity_rel
    identity_path.parent.mkdir(parents=True, exist_ok=True)
    identity_path.write_bytes((json.dumps(identity_payload, indent=2) + "\n").encode("utf-8"))

    config_initialized = False
    playbook_initialized = False
    preserved_existing: list[str] = []
    missing_host_entrypoints: list[str] = []
    next_steps: list[str] = []

    if runtime_only:
        missing_host_entrypoints = [rel for rel in HOST_ENTRYPOINT_PATHS if not (target_dir / rel).is_file()]
        if missing_host_entrypoints:
            next_steps.append(
                "Run 'forge install' to add agent-discoverable host entrypoints "
                f"({', '.join(missing_host_entrypoints)})."
            )
    else:
        # Non-destructively create or merge AGENTS.md and CLAUDE.md pointer blocks.
        for doc_rel in ("AGENTS.md", "CLAUDE.md"):
            tmpl = _load_template_text(doc_rel, _DEFAULT_HOST_ENTRYPOINT_MD)
            doc_path = target_dir / doc_rel
            if doc_path.is_file():
                existing = doc_path.read_text(encoding="utf-8")
                merged = _merge_forge_pointer_block(existing, tmpl)
                preserved_existing.append(doc_rel)
                if merged != existing:
                    doc_path.write_bytes(merged.replace("\r\n", "\n").encode("utf-8"))
            else:
                doc_path.write_bytes(_build_pointer_block(tmpl).replace("\r\n", "\n").encode("utf-8"))

        # Mirror SKILL.md into .claude/skills/ for Claude Code auto-discovery.
        src_skill = target_dir / ".agents" / "skills" / "autodev-protocol" / "SKILL.md"
        if src_skill.is_file():
            claude_skill = target_dir / ".claude" / "skills" / "autodev-protocol" / "SKILL.md"
            claude_skill.parent.mkdir(parents=True, exist_ok=True)
            claude_skill.write_bytes(src_skill.read_bytes())

        # Initialize .agents/PLAYBOOK.md only when absent.
        playbook_path = target_dir / ".agents" / "PLAYBOOK.md"
        if playbook_path.is_file():
            preserved_existing.append(".agents/PLAYBOOK.md")
        else:
            pb_tmpl = _load_template_text(".agents/PLAYBOOK.md", _DEFAULT_PLAYBOOK_MD)
            playbook_path.parent.mkdir(parents=True, exist_ok=True)
            playbook_path.write_bytes(pb_tmpl.replace("\r\n", "\n").encode("utf-8"))
            playbook_initialized = True

        # Initialize .agents/config.json only when absent (never clobber host config).
        cfg_path = target_dir / ".agents" / "config.json"
        if cfg_path.is_file():
            preserved_existing.append(".agents/config.json")
        else:
            default_cfg_json = _render_initial_config(
                target_dir.name or "YourProject",
                install_mode="vendored",
                forge_version=__version__,
            )
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_bytes(default_cfg_json.replace("\r\n", "\n").encode("utf-8"))
            config_initialized = True

    if update_config_mode:
        cfg_path = target_dir / ".agents" / "config.json"
        if cfg_path.is_file():
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg_data["install_mode"] = "vendored"
            cfg_data["forge_version"] = __version__
            cfg_path.write_bytes((json.dumps(cfg_data, indent=2) + "\n").encode("utf-8"))

    mode = "runtime_only" if runtime_only else "full"
    receipt: dict[str, Any] = {
        "ok": True,
        "mode": mode,
        "install_mode": "vendored",
        "repo_root": str(target_dir),
        "version": __version__,
        "installed_assets_count": len(runtime_digests),
        "runtime_assets_count": len(runtime_digests),
        "config_initialized": config_initialized,
        "coordination_initialized": coord_initialized,
        "playbook_initialized": playbook_initialized,
        "identity_path": identity_rel,
        "controller_version_path": controller_rel,
        "manifest_sha256": manifest_sha256,
        "source_origin": "agateon-forge",
    }
    if runtime_only:
        receipt["missing_host_entrypoints"] = missing_host_entrypoints
        receipt["next_steps"] = next_steps
    else:
        full_next_steps = [
            "Edit .agents/PLAYBOOK.md with your tech stack and test command.",
            "Configure policy and probe capabilities: python3 .agents/scripts/proto.py configure --mode single_goal --json && python3 .agents/scripts/proto.py probe-capabilities --json",
            "Commit installed Forge files and create your integration branch (e.g. git checkout -b dev/auto-dev && git push -u origin dev/auto-dev).",
            "Check readiness with 'forge status --brief' (or ask your AI agent to start your first Goal).",
        ]
        receipt["host_entrypoints"] = list(HOST_ENTRYPOINT_PATHS)
        receipt["preserved_existing"] = preserved_existing
        receipt["next_steps"] = full_next_steps

    if json_out:
        print(json.dumps(receipt, indent=2))
    else:
        print(
            f"[forge install] mode={mode} installed {len(runtime_digests)} runtime assets "
            f"(v{__version__}) into {target_dir / '.agents'}"
        )
        if runtime_only and next_steps:
            for step in next_steps:
                print(f"[forge init runtime] next_step: {step}")
        else:
            print(
                f"[forge install] config_initialized={config_initialized} "
                f"playbook_initialized={playbook_initialized} "
                f"coordination_initialized={coord_initialized} identity={identity_rel}"
            )
            print("[forge install] Next steps:")
            for idx, step in enumerate(receipt["next_steps"], start=1):
                print(f"  {idx}. {step}")
    return 0


def _handle_install_command(args: list[str], leading_repo_root: str | None, *, runtime_only: bool = False) -> int:
    prog = "forge init runtime" if runtime_only else "forge install"
    desc = (
        "Install bundled Forge runtime assets only (vendored, cross-platform, no Bash/WSL required)."
        if runtime_only
        else "Initialize Forge in a repository (Thin-Repo by default; use --mode vendored for air-gapped sandboxes)."
    )
    parser = argparse.ArgumentParser(prog=prog, description=desc)
    parser.add_argument(
        "--repo-root",
        default=leading_repo_root or os.getcwd(),
        help="Target repository root directory (defaults to current working directory).",
    )
    if not runtime_only:
        parser.add_argument(
            "--mode",
            choices=("thin", "vendored"),
            default="thin",
            help="Install mode: 'thin' (default, 0 scripts vendored) or 'vendored' (copies runtime scripts into .agents/).",
        )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a JSON setup receipt.",
    )
    ns = parser.parse_args(args)
    if runtime_only:
        return _install_runtime(Path(ns.repo_root), json_out=bool(ns.json), runtime_only=True)
    if ns.mode == "thin":
        return _install_thin(Path(ns.repo_root), json_out=bool(ns.json))
    return _install_runtime(Path(ns.repo_root), json_out=bool(ns.json), runtime_only=False)


def _handle_vendor_command(args: list[str], leading_repo_root: str | None) -> int:
    parser = argparse.ArgumentParser(
        prog="forge vendor",
        description="Vendor bundled Forge runtime scripts into .agents/ for air-gapped or bare-sandbox repos.",
    )
    parser.add_argument(
        "--repo-root",
        default=leading_repo_root or os.getcwd(),
        help="Target repository root directory (defaults to current working directory).",
    )
    parser.add_argument("--json", action="store_true", help="Emit a JSON receipt.")
    ns = parser.parse_args(args)
    return _install_runtime(
        Path(ns.repo_root),
        json_out=bool(ns.json),
        runtime_only=False,
        update_config_mode=True,
    )


def _handle_skill_command(args: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="forge skill",
        description="Print the bundled Forge autodev-protocol SKILL.md (or its file path).",
    )
    parser.add_argument("--path", action="store_true", help="Print only the bundled SKILL.md path.")
    parser.add_argument("--json", action="store_true", help="Emit JSON metadata and content.")
    ns = parser.parse_args(args)
    skill_path = get_runtime_dir() / "skills" / "autodev-protocol" / "SKILL.md"
    if not skill_path.is_file():
        print(f"ERROR: Bundled SKILL.md not found at {skill_path}", file=sys.stderr)
        return 2
    if ns.path:
        print(str(skill_path))
        return 0
    content = skill_path.read_text(encoding="utf-8")
    if ns.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "version": __version__,
                    "path": str(skill_path),
                    "bytes": len(content.encode("utf-8")),
                    "content": content,
                },
                indent=2,
            )
        )
        return 0
    sys.stdout.write(content)
    if not content.endswith("\n"):
        sys.stdout.write("\n")
    return 0


def _handle_protocol_command(args: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="forge protocol",
        description="Print bundled Forge protocol documentation (PROTOCOL.md, RELEASE-ACCEPTANCE.md, templates, adapters).",
    )
    parser.add_argument(
        "--topic",
        default="protocol",
        help="Documentation topic (default: protocol; use --list to see all topics).",
    )
    parser.add_argument("--list", action="store_true", help="List available protocol documentation topics.")
    parser.add_argument("--path", action="store_true", help="Print only the bundled document path.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(args)

    if ns.list:
        topics = sorted(_PROTOCOL_TOPICS.keys())
        if ns.json:
            print(json.dumps({"ok": True, "version": __version__, "topics": topics}, indent=2))
        else:
            for t in topics:
                print(t)
        return 0

    topic = str(ns.topic or "protocol").strip().lower()
    rel = _PROTOCOL_TOPICS.get(topic)
    if rel is None:
        msg = f"Unknown protocol topic {topic!r}. Available: {', '.join(sorted(_PROTOCOL_TOPICS))}"
        if ns.json:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    doc_path = get_runtime_dir() / rel
    if not doc_path.is_file():
        print(f"ERROR: Bundled protocol doc not found at {doc_path}", file=sys.stderr)
        return 2
    if ns.path:
        print(str(doc_path))
        return 0
    content = doc_path.read_text(encoding="utf-8")
    if ns.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "version": __version__,
                    "topic": topic,
                    "path": str(doc_path),
                    "content": content,
                },
                indent=2,
            )
        )
        return 0
    sys.stdout.write(content)
    if not content.endswith("\n"):
        sys.stdout.write("\n")
    return 0


def _handle_setup_host_command(args: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="forge setup-host",
        description="Install global user-level Forge skill files (~/.claude/skills, ~/.codex/skills) for Thin-Repo auto-discovery.",
    )
    parser.add_argument(
        "--home",
        default="",
        help="Override user home directory (defaults to Path.home()).",
    )
    parser.add_argument(
        "--agent",
        choices=("all", "claude", "codex"),
        default="all",
        help="Target agent home skill directory (default: all).",
    )
    parser.add_argument("--json", action="store_true", help="Emit a JSON receipt.")
    ns = parser.parse_args(args)

    home_dir = Path(ns.home).resolve() if ns.home else Path.home().resolve()
    skill_src = get_runtime_dir() / "skills" / "autodev-protocol" / "SKILL.md"
    if not skill_src.is_file():
        msg = f"Bundled SKILL.md not found at {skill_src}"
        if ns.json:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    data = skill_src.read_bytes()
    targets: list[Path] = []
    if ns.agent in ("all", "claude"):
        targets.append(home_dir / ".claude" / "skills" / "autodev-protocol" / "SKILL.md")
    if ns.agent in ("all", "codex"):
        targets.append(home_dir / ".codex" / "skills" / "autodev-protocol" / "SKILL.md")

    written: list[str] = []
    for dst in targets:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        written.append(str(dst))

    receipt = {
        "ok": True,
        "version": __version__,
        "home": str(home_dir),
        "installed_skills": written,
    }
    if ns.json:
        print(json.dumps(receipt, indent=2))
    else:
        print(f"[forge setup-host] installed global Forge skill (v{__version__}):")
        for p in written:
            print(f"  - {p}")
    return 0


def _collect_managed_runtime_paths(manifest: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    """Return (all_managed_rel_paths, asset_src_by_dst) verified against manifest.json."""
    preserved = {
        str(p).replace("\\", "/").rstrip("/")
        for p in manifest.get("preserved_host_paths", [])
    }
    managed: list[str] = []
    src_by_dst: dict[str, str] = {}
    for item in manifest.get("runtime_assets", []):
        dst = _safe_rel(str(item.get("dst", "")), "runtime_assets.dst")
        src = _safe_rel(str(item.get("src", "")), "runtime_assets.src")
        if dst in preserved or any(dst.startswith(p + "/") for p in preserved):
            continue
        managed.append(dst)
        src_by_dst[dst] = src
    for extra in _MANAGED_EXTRA_FILES:
        if extra not in managed:
            managed.append(extra)
    return managed, src_by_dst


def _load_install_receipt_assets(target_dir: Path) -> dict[str, str]:
    """Load verified per-asset SHA-256 digests from `.agents/forge-install.json` if present."""
    receipt_path = target_dir / ".agents" / "forge-install.json"
    if not receipt_path.is_file():
        return {}
    try:
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    assets = data.get("assets")
    if not isinstance(assets, dict):
        return {}
    return {
        str(k).replace("\\", "/"): str(v).strip().lower()
        for k, v in assets.items()
        if isinstance(v, str) and len(v.strip()) == 64
    }


def _is_verified_managed_file(
    target_dir: Path,
    rel: str,
    src_by_dst: dict[str, str],
    runtime_dir: Path,
    receipt_assets: dict[str, str],
) -> tuple[bool, bool]:
    """Return ``(ownership_verified, matches_current_bundle)`` for an existing managed path.

    A file is ownership-verified ONLY if its SHA-256 matches either:
    1. the current bundled runtime asset digest, OR
    2. the digest recorded in `.agents/forge-install.json` at install time (for older versions).
    Metadata JSON files (forge-install.json, controller-version.json) are verified structurally.
    """
    fp = target_dir / rel
    raw = fp.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()

    if rel in (".agents/forge-install.json", ".agents/controller-version.json"):
        try:
            meta = json.loads(raw.decode("utf-8"))
            ok_meta = (
                isinstance(meta, dict)
                and meta.get("schema_version") == 1
                and ("manifest_sha256" in meta or meta.get("source_origin") == "agateon-forge")
            )
            return ok_meta, ok_meta
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False, False

    if rel == ".claude/skills/autodev-protocol/SKILL.md":
        bundled_skill = runtime_dir / "skills" / "autodev-protocol" / "SKILL.md"
        bundled_sha = hashlib.sha256(bundled_skill.read_bytes()).hexdigest() if bundled_skill.is_file() else ""
        recorded_sha = receipt_assets.get(".agents/skills/autodev-protocol/SKILL.md", "")
        matches_bundle = bool(bundled_sha and actual_sha == bundled_sha)
        verified = matches_bundle or bool(recorded_sha and actual_sha == recorded_sha)
        return verified, matches_bundle

    src_rel = src_by_dst.get(rel)
    bundled_sha = ""
    if src_rel:
        src_p = runtime_dir / src_rel.removeprefix("runtime/")
        if src_p.is_file():
            bundled_sha = hashlib.sha256(src_p.read_bytes()).hexdigest()
    recorded_sha = receipt_assets.get(rel, "")
    matches_bundle = bool(bundled_sha and actual_sha == bundled_sha)
    verified = matches_bundle or bool(recorded_sha and actual_sha == recorded_sha)
    return verified, matches_bundle


def _detect_repo_mode(target_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """Inspect a repository to determine its install_mode, vendored files, ownership, and drift."""
    managed, src_by_dst = _collect_managed_runtime_paths(manifest)
    runtime_dir = get_runtime_dir()
    receipt_assets = _load_install_receipt_assets(target_dir)
    present_managed: list[str] = []
    verified_managed: list[str] = []
    unverified_managed: list[str] = []
    drifted_files: list[str] = []
    for rel in managed:
        p = target_dir / rel
        if p.is_file():
            present_managed.append(rel)
            verified, matches_bundle = _is_verified_managed_file(
                target_dir, rel, src_by_dst, runtime_dir, receipt_assets
            )
            if verified:
                verified_managed.append(rel)
            else:
                unverified_managed.append(rel)
            if not matches_bundle and rel in src_by_dst:
                drifted_files.append(rel)

    cfg_path = target_dir / ".agents" / "config.json"
    cfg_data: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cfg_data = {}

    declared_mode = str(cfg_data.get("install_mode") or "").strip().lower()
    has_scripts = (target_dir / ".agents" / "scripts" / "proto.py").is_file()
    if not cfg_path.is_file() and not present_managed:
        inferred_mode = "uninitialized"
    elif has_scripts and declared_mode == "thin":
        inferred_mode = "hybrid"
    elif has_scripts or len(present_managed) > 0:
        inferred_mode = "vendored"
    else:
        inferred_mode = "thin"

    return {
        "inferred_mode": inferred_mode,
        "declared_mode": declared_mode or None,
        "config": cfg_data,
        "present_managed": present_managed,
        "verified_managed": verified_managed,
        "unverified_managed": unverified_managed,
        "drifted_files": drifted_files,
    }


def _update_ci_workflow_refs(target_dir: Path, target_version: str, *, dry_run: bool = False) -> list[str]:
    """Update ``agateon/forge/.github/workflows/protocol-gate.yml@v...`` refs in host workflows."""
    wf_dir = target_dir / ".github" / "workflows"
    if not wf_dir.is_dir():
        return []
    tag = f"v{target_version.lstrip('v')}"
    updated: list[str] = []
    for yml in sorted(wf_dir.glob("*.yml")) + sorted(wf_dir.glob("*.yaml")):
        if not yml.is_file():
            continue
        text = yml.read_text(encoding="utf-8")
        new_text = _WORKFLOW_GATE_REF_RE.sub(rf"\g<1>{tag}", text)
        new_text = _WORKFLOW_FORGE_REF_RE.sub(rf"\g<1>{tag}", new_text)
        new_text = _WORKFLOW_INPUT_FORGE_REF_RE.sub(rf"\g<1>{tag}", new_text)
        if new_text != text:
            rel = yml.relative_to(target_dir).as_posix()
            updated.append(rel)
            if not dry_run:
                yml.write_bytes(new_text.replace("\r\n", "\n").encode("utf-8"))
    return updated


def _handle_doctor_command(args: list[str], leading_repo_root: str | None) -> int:
    parser = argparse.ArgumentParser(
        prog="forge doctor",
        description="Inspect Forge installation mode, version compatibility, vendored drift, and host health.",
    )
    parser.add_argument(
        "--repo-root",
        default=leading_repo_root or os.getcwd(),
        help="Target repository root directory (defaults to current working directory).",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON report.")
    ns = parser.parse_args(args)

    target_dir = Path(ns.repo_root).resolve()
    manifest, _ = _load_manifest()
    sc_mod = _load_schema_compat()
    info = _detect_repo_mode(target_dir, manifest)
    cfg = info["config"]
    req_ver = str(cfg.get("forge_version") or "").strip()
    compat = sc_mod.check_forge_version_compat(__version__, req_ver)

    host_files = {
        rel: (target_dir / rel).is_file()
        for rel in (
            ".agents/config.json",
            ".agents/coordination.json",
            ".agents/PLAYBOOK.md",
            "AGENTS.md",
            "CLAUDE.md",
        )
    }
    archive_present = (target_dir / ".agents" / "archive").is_dir()

    recommendations: list[str] = []
    if info["inferred_mode"] == "uninitialized":
        recommendations.append("Run 'forge install' to initialize Thin-Repo Forge project files.")
    elif info["inferred_mode"] == "vendored":
        recommendations.append(
            "Repository uses vendored scripts. Run 'forge upgrade --to-thin --dry-run' to preview lossless migration to Thin-Repo mode."
        )
    elif info["inferred_mode"] == "hybrid":
        recommendations.append(
            "Config declares install_mode='thin' but vendored scripts remain. Run 'forge upgrade --to-thin' to clean managed runtime files."
        )
    if not compat["ok"]:
        recommendations.append(compat["remediation"])
    if info["drifted_files"]:
        recommendations.append(
            f"{len(info['drifted_files'])} vendored runtime file(s) differ from CLI v{__version__}; run 'forge upgrade' or 'forge upgrade --to-thin'."
        )

    report: dict[str, Any] = {
        "ok": bool(compat["ok"]) and info["inferred_mode"] != "uninitialized",
        "repo_root": str(target_dir),
        "cli_version": __version__,
        "install_mode": info["inferred_mode"],
        "declared_install_mode": info["declared_mode"],
        "project_forge_version": req_ver,
        "version_compat": compat,
        "vendored_files_count": len(info["present_managed"]),
        "drifted_files_count": len(info["drifted_files"]),
        "drifted_files": info["drifted_files"],
        "archive_present": archive_present,
        "host_files": host_files,
        "recommendations": recommendations,
    }
    if ns.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"[forge doctor] repo={target_dir}")
        print(f"  cli_version:           {__version__}")
        print(f"  install_mode:          {info['inferred_mode']} (declared={info['declared_mode'] or 'none'})")
        print(f"  project_forge_version: {req_ver or '(unset)'}")
        print(f"  version_compat:        {compat['level']} ({compat['reason']})")
        print(f"  vendored_files_count:  {len(info['present_managed'])} (drifted={len(info['drifted_files'])})")
        print(f"  archive_present:       {archive_present} (untouched exemption active)")
        if recommendations:
            print("  recommendations:")
            for rec in recommendations:
                print(f"    - {rec}")
    return 0 if report["ok"] else 1


def _handle_upgrade_command(args: list[str], leading_repo_root: str | None) -> int:
    parser = argparse.ArgumentParser(
        prog="forge upgrade",
        description="Upgrade Forge project metadata/CI refs, or migrate vendored repos losslessly to Thin-Repo (--to-thin).",
    )
    parser.add_argument(
        "--repo-root",
        default=leading_repo_root or os.getcwd(),
        help="Target repository root directory (defaults to current working directory).",
    )
    parser.add_argument(
        "--to",
        dest="target_version",
        default="",
        help="Target Forge version to pin in .agents/config.json and CI workflow refs (defaults to active CLI version).",
    )
    parser.add_argument(
        "--to-thin",
        action="store_true",
        help="Migrate a vendored repository to Thin-Repo mode by removing ownership-verified managed runtime files while preserving all project data.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without writing or removing any files.",
    )
    parser.add_argument(
        "--force-remove-modified",
        action="store_true",
        help="Allow --to-thin to remove managed paths whose content was locally modified or lacks a trusted install digest (still backed up first).",
    )
    parser.add_argument(
        "--backup-dir",
        default="",
        help="Optional directory for recoverable pre-migration backup snapshot (defaults to .tmp/forge-migration-backup-<ts>).",
    )
    parser.add_argument("--json", action="store_true", help="Emit a JSON receipt.")
    ns = parser.parse_args(args)

    target_dir = Path(ns.repo_root).resolve()
    if not target_dir.is_dir():
        msg = f"Target repository root does not exist or is not a directory: {target_dir}"
        if ns.json:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    sc_mod = _load_schema_compat()
    target_ver_raw = str(ns.target_version or __version__).strip().lstrip("v")
    try:
        target_ver = sc_mod.format_canonical_semver(target_ver_raw)
    except ValueError as exc:
        if ns.json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    manifest, _ = _load_manifest()
    info = _detect_repo_mode(target_dir, manifest)
    cfg_path = target_dir / ".agents" / "config.json"

    preserved_list: list[str] = []
    for p in manifest.get("preserved_host_paths", []):
        rel = str(p).replace("\\", "/")
        if (target_dir / rel.rstrip("/")).exists():
            preserved_list.append(rel)

    removed_files: list[str] = []
    updated_files: list[str] = []
    backup_dir_str = ""

    if ns.to_thin:
        active_goals = _find_active_goals_for_migration(target_dir)
        if active_goals:
            msg = (
                f"Refusing --to-thin while active Goal(s) exist ({', '.join(active_goals)}). "
                "Complete and archive the active Goal first (`forge archive` / `proto.py archive`) "
                "so in-flight tasks do not lose vendored script paths mid-Goal."
            )
            payload = {
                "ok": False,
                "error": "active_goal_in_progress",
                "message": msg,
                "repo_root": str(target_dir),
                "active_goals": active_goals,
                "preserved_host_paths": preserved_list,
            }
            if ns.json:
                print(json.dumps(payload, indent=2))
            else:
                print(f"ERROR: {msg}", file=sys.stderr)
            return 2

        unverified = [r for r in info["unverified_managed"] if not sc_mod.is_archived_path(r)]
        if unverified and not ns.force_remove_modified:
            msg = (
                f"Refusing --to-thin: {len(unverified)} managed path(s) have local modifications "
                f"or lack a verified Forge install digest ({', '.join(unverified[:5])}). "
                "Inspect/preserve your customizations, or re-run with --force-remove-modified "
                "(a recoverable backup snapshot will still be written)."
            )
            payload = {
                "ok": False,
                "error": "unverified_or_modified_managed_files",
                "message": msg,
                "repo_root": str(target_dir),
                "unverified_or_modified_files": unverified,
                "verified_files_count": len(info["verified_managed"]),
                "preserved_host_paths": preserved_list,
            }
            if ns.json:
                print(json.dumps(payload, indent=2))
            else:
                print(f"ERROR: {msg}", file=sys.stderr)
            return 2

        candidates = [r for r in info["present_managed"] if not sc_mod.is_archived_path(r)]

        # Write recoverable backup snapshot before deleting any file.
        if not ns.dry_run and candidates:
            ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup_root = (
                Path(ns.backup_dir).resolve()
                if ns.backup_dir
                else (target_dir / ".tmp" / f"forge-migration-backup-{ts}")
            )
            backup_root.mkdir(parents=True, exist_ok=True)
            for rel in candidates + [".agents/config.json", "AGENTS.md", "CLAUDE.md"]:
                src_p = target_dir / rel
                if src_p.is_file():
                    dst_p = backup_root / rel
                    dst_p.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_p, dst_p)
            backup_dir_str = str(backup_root)

        for rel in candidates:
            removed_files.append(rel)
            if not ns.dry_run:
                fp = target_dir / rel
                if fp.is_file():
                    fp.unlink()

        if not ns.dry_run:
            for d_rel in _PRUNABLE_MANAGED_DIRS:
                dp = target_dir / d_rel
                if dp.is_dir():
                    try:
                        # Only remove if completely empty (never deletes user files).
                        next(dp.iterdir())
                    except StopIteration:
                        dp.rmdir()

        # Update config.json -> install_mode="thin", forge_version=target_ver
        if cfg_path.is_file():
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
        else:
            cfg_data = json.loads(
                _render_initial_config(
                    target_dir.name or "YourProject",
                    install_mode="thin",
                    forge_version=target_ver,
                )
            )
        cfg_data["install_mode"] = "thin"
        cfg_data["forge_version"] = target_ver
        updated_files.append(".agents/config.json")
        if not ns.dry_run:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_bytes((json.dumps(cfg_data, indent=2) + "\n").encode("utf-8"))

        # Ensure deterministic LF line endings for .agents/ evidence & state files
        if _ensure_agents_gitattributes(target_dir, dry_run=bool(ns.dry_run)):
            updated_files.append(".agents/.gitattributes")

        # Update AGENTS.md / CLAUDE.md pointer blocks to Thin-Repo pointers
        # (including legacy un-delimited vendored files without losing custom user prose)
        for doc_rel in ("AGENTS.md", "CLAUDE.md"):
            doc_path = target_dir / doc_rel
            if doc_path.is_file():
                existing = doc_path.read_text(encoding="utf-8")
                merged = _merge_forge_pointer_block(
                    existing,
                    _DEFAULT_THIN_HOST_ENTRYPOINT_MD,
                    force_update_existing=True,
                    prepend_on_legacy=True,
                )
                if merged != existing:
                    updated_files.append(doc_rel)
                    if not ns.dry_run:
                        doc_path.write_bytes(merged.replace("\r\n", "\n").encode("utf-8"))

        updated_files.extend(_update_ci_workflow_refs(target_dir, target_ver, dry_run=bool(ns.dry_run)))
        target_mode = "thin"
    elif info["inferred_mode"] == "vendored":
        # Vendored -> Vendored upgrade
        target_mode = "vendored"
        if not ns.dry_run:
            _install_runtime(target_dir, json_out=False, runtime_only=True, update_config_mode=False)
        if cfg_path.is_file():
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
            cfg_data["install_mode"] = "vendored"
            cfg_data["forge_version"] = target_ver
            updated_files.append(".agents/config.json")
            if not ns.dry_run:
                cfg_path.write_bytes((json.dumps(cfg_data, indent=2) + "\n").encode("utf-8"))
        updated_files.extend(_update_ci_workflow_refs(target_dir, target_ver, dry_run=bool(ns.dry_run)))
    else:
        # Thin -> Thin upgrade (minimal 2-line diff: config.json forge_version + CI ref)
        target_mode = "thin"
        if cfg_path.is_file():
            cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
        else:
            cfg_data = json.loads(
                _render_initial_config(
                    target_dir.name or "YourProject",
                    install_mode="thin",
                    forge_version=target_ver,
                )
            )
        cfg_data["install_mode"] = "thin"
        cfg_data["forge_version"] = target_ver
        updated_files.append(".agents/config.json")
        if not ns.dry_run:
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_bytes((json.dumps(cfg_data, indent=2) + "\n").encode("utf-8"))
        updated_files.extend(_update_ci_workflow_refs(target_dir, target_ver, dry_run=bool(ns.dry_run)))

    receipt: dict[str, Any] = {
        "ok": True,
        "dry_run": bool(ns.dry_run),
        "repo_root": str(target_dir),
        "previous_mode": info["inferred_mode"],
        "target_mode": target_mode,
        "target_version": target_ver,
        "removed_files_count": len(removed_files),
        "removed_files": removed_files,
        "updated_files": updated_files,
        "preserved_host_paths": preserved_list,
        "backup_dir": backup_dir_str,
    }
    if ns.json:
        print(json.dumps(receipt, indent=2))
    else:
        prefix = "[forge upgrade --dry-run]" if ns.dry_run else "[forge upgrade]"
        print(
            f"{prefix} mode: {info['inferred_mode']} -> {target_mode}, "
            f"forge_version={target_ver}, removed={len(removed_files)}, updated={len(updated_files)}"
        )
        if updated_files:
            print(f"{prefix} updated: {', '.join(updated_files)}")
        if removed_files:
            print(f"{prefix} removed {len(removed_files)} ownership-verified managed runtime file(s).")
        if preserved_list:
            print(f"{prefix} preserved untouched: {', '.join(preserved_list)}")
    return 0


def _enforce_project_version_compat(repo_root: Path, argv: list[str]) -> int | None:
    """Fail-closed if the repository's ``.agents/config.json`` requires a newer/incompatible CLI."""
    if os.environ.get("FORGE_SKIP_VERSION_CHECK", "").strip() in ("1", "true", "yes"):
        return None
    if any(tok in ("-h", "--help", "--help-all") for tok in argv):
        return None
    cfg_path = repo_root / ".agents" / "config.json"
    if not cfg_path.is_file():
        return None
    try:
        cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    req_ver = str(cfg_data.get("forge_version") or "").strip()
    if not req_ver:
        return None
    sc_mod = _load_schema_compat()
    compat = sc_mod.check_forge_version_compat(__version__, req_ver)
    if compat["ok"]:
        return None

    if "--json" in argv:
        print(json.dumps({"ok": False, "error": "forge_version_incompatible", **compat}, indent=2))
    else:
        print(f"ERROR: {compat['reason']}", file=sys.stderr)
        if compat.get("remediation"):
            print(f"HINT:  {compat['remediation']}", file=sys.stderr)
    return 2


def _load_proto_module() -> Any:
    """Load bundled ``proto.py`` under a private module name."""
    scripts_dir = get_scripts_dir()
    proto_path = scripts_dir / "proto.py"
    if not proto_path.is_file():
        raise FileNotFoundError(f"Bundled proto.py not found at {proto_path}")

    private_name = "_agateon_forge_bundled_proto"
    cached = sys.modules.get(private_name)
    if cached is not None:
        return cached

    scripts_str = str(scripts_dir)
    added_path = False
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
        added_path = True

    prev_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location(private_name, proto_path)
        if spec is None or spec.loader is None:
            raise ImportError(f"Unable to load spec for bundled proto.py at {proto_path}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[private_name] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        sys.modules.pop(private_name, None)
        raise
    finally:
        sys.dont_write_bytecode = prev_dont_write
        if added_path and scripts_str in sys.path:
            try:
                sys.path.remove(scripts_str)
            except ValueError:
                pass


def _run_hygiene(args: list[str], leading_root: str | None) -> int:
    hygiene_path = get_scripts_dir() / "hygiene_check.py"
    effective_args = list(args)
    if not _has_repo_root_flag(effective_args) and not any(t in ("-h", "--help") for t in effective_args):
        effective_args = ["--repo-root", leading_root or os.getcwd(), *effective_args]
    repo_root = _extract_repo_root_from_argv(effective_args, leading_root)
    compat_rc = _enforce_project_version_compat(repo_root, effective_args)
    if compat_rc is not None:
        return compat_rc
    mod = _load_private_module("_agateon_forge_bundled_hygiene", hygiene_path, with_scripts_path=True)
    return int(mod.main(effective_args))


def _run_loop(args: list[str], leading_root: str | None) -> int:
    loop_path = get_scripts_dir() / "forge-loop.py"
    repo_root = Path(leading_root or os.getcwd()).resolve()
    compat_rc = _enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    mod = _load_private_module("_agateon_forge_bundled_loop", loop_path, with_scripts_path=True)
    if hasattr(mod, "REPO_ROOT"):
        mod.REPO_ROOT = repo_root
    return int(mod.main(args))


def _run_connector(args: list[str], leading_root: str | None) -> int:
    conn_path = get_scripts_dir() / "connector_turn.py"
    effective_args = list(args)
    if not _has_repo_root_flag(effective_args) and not any(t in ("-h", "--help") for t in effective_args):
        effective_args = ["--repo-root", leading_root or os.getcwd(), *effective_args]
    repo_root = _extract_repo_root_from_argv(effective_args, leading_root)
    compat_rc = _enforce_project_version_compat(repo_root, effective_args)
    if compat_rc is not None:
        return compat_rc
    mod = _load_private_module("_agateon_forge_bundled_connector", conn_path, with_scripts_path=True)
    prev_argv = sys.argv
    sys.argv = ["forge connector", *effective_args]
    try:
        return int(mod.main())
    finally:
        sys.argv = prev_argv



def _load_user_control_module() -> Any:
    scripts_dir = get_scripts_dir()
    scripts_str = str(scripts_dir)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    import importlib
    return importlib.import_module("forge_lib.user_control")


def _handle_run_command(args: list[str], leading_root: str | None) -> int:
    parser = argparse.ArgumentParser(
        prog="forge run",
        description="Unified one-command entrypoint: run an active Goal or autonomously initialize one from natural language / --input file.",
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
    compat_rc = _enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    uc = _load_user_control_module()
    res = uc.run_user_goal(
        repo_root,
        prompt=" ".join(ns.prompt).strip(),
        input_file=ns.input_file,
        goal_id=ns.goal_id,
        harness=ns.harness,
        detach=bool(ns.detach),
        sensitive=bool(ns.sensitive),
        dry_run=bool(ns.dry_run),
        max_rounds=ns.max_rounds,
        loop_script=get_scripts_dir() / "forge-loop.py",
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


def _handle_user_status_command(args: list[str], leading_root: str | None) -> int:
    # Preserve backward compatibility for `forge status --brief` and legacy proto.py flags
    if "--brief" in args or "--format" in args:
        proto_args = ["status", *args]
        if leading_root and not _has_repo_root_flag(proto_args):
            proto_args = ["--repo-root", leading_root, *proto_args]
        elif not _has_repo_root_flag(proto_args):
            proto_args = ["--repo-root", os.getcwd(), *proto_args]
        repo_root = _extract_repo_root_from_argv(proto_args, leading_root)
        compat_rc = _enforce_project_version_compat(repo_root, proto_args)
        if compat_rc is not None:
            return compat_rc
        proto_mod = _load_proto_module()
        return int(proto_mod.main(proto_args))

    parser = argparse.ArgumentParser(
        prog="forge status",
        description="Inspect active Goal status, control state, detached PID liveness, and manual Git changes.",
    )
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--goal", dest="goal_id", default="", help="Optional Goal ID.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(args)

    repo_root = Path(ns.repo_root).resolve()
    compat_rc = _enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    uc = _load_user_control_module()
    res = uc.get_user_status(repo_root, goal_id=ns.goal_id or None)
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
            print(f"  manual_git_changes: dirty={len(mg.get('dirty_files', []))} commits={len(mg.get('commits_since_pause', []))}")
        if res.get("remediation"):
            print(f"  next: {res['remediation']}")
    return 0 if res.get("ok") else 2


def _handle_pause_stop_command(args: list[str], leading_root: str | None, *, mode: str) -> int:
    parser = argparse.ArgumentParser(
        prog=f"forge {mode}",
        description=f"{mode.capitalize()} the active Goal: fence leases, terminate detached subprocesses, and leave Git ready for takeover.",
    )
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--goal", dest="goal_id", default="", help="Optional Goal ID.")
    parser.add_argument("--reason", default="", help="Optional pause/stop reason.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(args)

    repo_root = Path(ns.repo_root).resolve()
    compat_rc = _enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    uc = _load_user_control_module()
    res = uc.pause_or_stop_goal(repo_root, mode=mode, goal_id=ns.goal_id or None, reason=ns.reason)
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


def _handle_resume_command(args: list[str], leading_root: str | None) -> int:
    parser = argparse.ArgumentParser(
        prog="forge resume",
        description="Resume a paused/stopped Goal, detecting manual Git changes and flagging stale evidence.",
    )
    parser.add_argument("--repo-root", default=leading_root or os.getcwd(), help="Target repository root.")
    parser.add_argument("--goal", dest="goal_id", default="", help="Optional Goal ID.")
    parser.add_argument("--run", dest="run_now", action="store_true", help="Immediately invoke forge run after resuming.")
    parser.add_argument("--detach", action="store_true", help="Immediately spawn detached runner after resuming.")
    parser.add_argument("--harness", default="", help="Optional harness when combined with --run/--detach.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    ns = parser.parse_args(args)

    repo_root = Path(ns.repo_root).resolve()
    compat_rc = _enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    uc = _load_user_control_module()
    res = uc.resume_goal(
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


def _handle_revise_command(args: list[str], leading_root: str | None) -> int:
    parser = argparse.ArgumentParser(
        prog="forge revise",
        description="Inject a user correction into the active Goal, bumping goal_revision + fencing_token atomically.",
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
    compat_rc = _enforce_project_version_compat(repo_root, args)
    if compat_rc is not None:
        return compat_rc
    uc = _load_user_control_module()
    res = uc.revise_user_goal(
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


def main(argv: list[str] | None = None) -> int:
    """Invoke the unified Agateon Forge CLI."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    if raw_argv and raw_argv[0] in ("--version", "-V"):
        print(f"agateon-forge {__version__}")
        return 0

    leading_root, rest = _extract_leading_repo_root(raw_argv)

    # Lifecycle, knowledge, and host setup subcommands (bypass startup version lock)
    if rest:
        cmd = rest[0]
        if cmd == "install":
            return _handle_install_command(rest[1:], leading_root, runtime_only=False)
        if len(rest) >= 2 and cmd == "init" and rest[1] == "runtime":
            return _handle_install_command(rest[2:], leading_root, runtime_only=True)
        if cmd == "vendor":
            return _handle_vendor_command(rest[1:], leading_root)
        if cmd == "upgrade":
            return _handle_upgrade_command(rest[1:], leading_root)
        if cmd == "doctor":
            return _handle_doctor_command(rest[1:], leading_root)
        if cmd == "skill":
            return _handle_skill_command(rest[1:])
        if cmd == "protocol":
            return _handle_protocol_command(rest[1:])
        if cmd == "setup-host":
            return _handle_setup_host_command(rest[1:])
        if cmd == "run":
            return _handle_run_command(rest[1:], leading_root)
        if cmd == "status":
            return _handle_user_status_command(rest[1:], leading_root)
        if cmd == "pause":
            return _handle_pause_stop_command(rest[1:], leading_root, mode="pause")
        if cmd == "stop":
            return _handle_pause_stop_command(rest[1:], leading_root, mode="stop")
        if cmd == "resume":
            return _handle_resume_command(rest[1:], leading_root)
        if cmd == "revise":
            return _handle_revise_command(rest[1:], leading_root)
        if cmd == "hygiene":
            return _run_hygiene(rest[1:], leading_root)
        if cmd == "loop":
            return _run_loop(rest[1:], leading_root)
        if cmd == "connector":
            return _run_connector(rest[1:], leading_root)
        if cmd == "proto":
            proto_args = rest[1:]
            if leading_root and not _has_repo_root_flag(proto_args):
                proto_args = ["--repo-root", leading_root, *proto_args]
            elif not _has_repo_root_flag(proto_args) and proto_args and proto_args[0] not in ("-h", "--help", "--help-all"):
                proto_args = ["--repo-root", os.getcwd(), *proto_args]
            repo_root = _extract_repo_root_from_argv(proto_args, leading_root)
            compat_rc = _enforce_project_version_compat(repo_root, proto_args)
            if compat_rc is not None:
                return compat_rc
            proto_mod = _load_proto_module()
            return int(proto_mod.main(proto_args))

    # Backward-compatible top-level passthrough to bundled proto.py
    effective_argv = list(raw_argv)
    if not _has_repo_root_flag(effective_argv):
        if effective_argv and effective_argv[0] in ("-h", "--help", "--help-all"):
            pass
        elif not effective_argv:
            pass
        else:
            effective_argv = ["--repo-root", os.getcwd(), *effective_argv]

    if effective_argv and effective_argv[0] not in ("-h", "--help", "--help-all"):
        repo_root = _extract_repo_root_from_argv(effective_argv, leading_root)
        compat_rc = _enforce_project_version_compat(repo_root, effective_argv)
        if compat_rc is not None:
            return compat_rc

    proto_mod = _load_proto_module()
    return int(proto_mod.main(effective_argv))


if __name__ == "__main__":
    raise SystemExit(main())
