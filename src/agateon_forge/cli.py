"""Console entrypoint for the ``forge`` CLI (Goal V513-C5, W525-C4).

Loads the bundled ``runtime/scripts/proto.py`` privately without polluting
global ``site-packages`` with top-level ``proto`` or ``forge_lib`` modules,
and provides a pure-Python cross-platform ``forge install`` (alias:
``forge init runtime``) installer that requires zero Bash or WSL on Windows.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__, get_runtime_dir, get_scripts_dir


def _has_repo_root_flag(argv: list[str]) -> bool:
    for tok in argv:
        if tok == "--repo-root" or tok.startswith("--repo-root="):
            return True
    return False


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


def _load_private_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load spec for {path}")
    mod = importlib.util.module_from_spec(spec)
    prev_dont_write = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = prev_dont_write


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

_DEFAULT_PLAYBOOK_MD = """# Project Playbook

- **Tech Stack**: <fill in language / framework>
- **Test Command**: `<fill in test command>`
- **Hard Invariants**:
  - <fill in project-specific rules>
- **Workspace 3-Zone Boundary** *(will the product or a future teammate still need this in 6 months?)*:
  - **Product truth** (your existing code/test/doc layout): update long-lived assets in place; never drop per-Goal/per-Task scratch files here. If existing standalone docs or special folders trigger `hygiene_check.py`, whitelist them in `.agents/config.json` (`hygiene.ignore_globs` / `hygiene.standard_entrypoints`).
  - **Active Goal box** (`.agents/goals/<gid>/` & `.agents/goals/<gid>/evidence/`, with backward-compatible read support for legacy v0.4.8 layouts): keep all Goal-scoped state and sanitized evidence here (no per-task `.md`); archive intact via `proto.py archive`.
  - **Scratch** (`$TMPDIR` or `.tmp/`): temporary logs, probes, commit messages (`.tmp/commit_msg.txt`); never commit to Git.
"""


def _load_template_text(rel_path: str, fallback: str) -> str:
    """Load template text from a repo checkout if available, otherwise use the bundled default."""
    candidate = Path(__file__).resolve().parents[2] / "templates" / rel_path
    if candidate.is_file():
        return candidate.read_text(encoding="utf-8")
    return fallback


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


def _install_runtime(repo_root: Path, *, json_out: bool = False, runtime_only: bool = False) -> int:
    """Install bundled Forge runtime assets (and optionally full host entrypoints) into ``<repo_root>``."""
    target_dir = repo_root.resolve()
    if not target_dir.is_dir():
        msg = f"Target repository root does not exist or is not a directory: {target_dir}"
        if json_out:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    runtime_dir = get_runtime_dir()
    manifest_path = runtime_dir / "manifest.json"
    if not manifest_path.is_file():
        msg = f"Bundled runtime manifest not found at {manifest_path}"
        if json_out:
            print(json.dumps({"ok": False, "error": msg}, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 2

    manifest_bytes = manifest_path.read_bytes()
    manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    manifest = json.loads(manifest_bytes.decode("utf-8"))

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

    # Initialize unified empty coordination state only when absent and not a legacy v0.4 host.
    coord_initialized = False
    coord_path = target_dir / ".agents" / "coordination.json"
    is_legacy = (target_dir / ".agents" / "lock.json").exists() or (target_dir / ".agents" / "current").exists()
    if not coord_path.exists() and not is_legacy:
        coord_mod_path = target_dir / ".agents" / "scripts" / "forge_lib" / "coordination.py"
        if coord_mod_path.is_file():
            coord_mod = _load_private_module("_agateon_forge_install_coord", coord_mod_path)
            coord_payload = coord_mod._ensure_coord_defaults({})
        else:
            coord_payload = _default_coordination_payload()
        coord_path.parent.mkdir(parents=True, exist_ok=True)
        coord_path.write_bytes((json.dumps(coord_payload, indent=2) + "\n").encode("utf-8"))
        goals_gitkeep = target_dir / ".agents" / "goals" / ".gitkeep"
        if not goals_gitkeep.exists():
            goals_gitkeep.parent.mkdir(parents=True, exist_ok=True)
            goals_gitkeep.write_bytes(b"")
        coord_initialized = True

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
                if merged == existing:
                    preserved_existing.append(doc_rel)
                else:
                    preserved_existing.append(doc_rel)
                    doc_path.write_bytes(merged.replace("\r\n", "\n").encode("utf-8"))
            else:
                doc_path.write_bytes(_build_pointer_block(tmpl).replace("\r\n", "\n").encode("utf-8"))

        # Mirror SKILL.md into .claude/skills/ for Claude Code auto-discovery (matching install.sh).
        src_skill = target_dir / ".agents" / "skills" / "autodev-protocol" / "SKILL.md"
        if src_skill.is_file():
            claude_skill = target_dir / ".claude" / "skills" / "autodev-protocol" / "SKILL.md"
            claude_skill.parent.mkdir(parents=True, exist_ok=True)
            claude_skill.write_bytes(src_skill.read_bytes())

        # Initialize .agents/PLAYBOOK.md only when absent (never overwrite user edits).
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
            cfg_mod_path = target_dir / ".agents" / "scripts" / "forge_lib" / "config_policy.py"
            if cfg_mod_path.is_file():
                cfg_mod = _load_private_module("_agateon_forge_install_cfg", cfg_mod_path)
                default_cfg_json = cfg_mod.render_default_config_json(project_name=target_dir.name or "YourProject")
            else:
                default_cfg_json = json.dumps({"schema_version": 1, "project_name": target_dir.name or "YourProject"}, indent=2) + "\n"
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_bytes(default_cfg_json.replace("\r\n", "\n").encode("utf-8"))
            config_initialized = True

    mode = "runtime_only" if runtime_only else "full"
    receipt: dict[str, Any] = {
        "ok": True,
        "mode": mode,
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
        "Install bundled Forge runtime assets only (cross-platform, no Bash/WSL required)."
        if runtime_only
        else "Full non-destructive Forge host onboarding (runtime assets + AGENTS.md/CLAUDE.md/PLAYBOOK.md/config.json)."
    )
    parser = argparse.ArgumentParser(prog=prog, description=desc)
    parser.add_argument(
        "--repo-root",
        default=leading_repo_root or os.getcwd(),
        help="Target repository root directory (defaults to current working directory).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a JSON setup receipt.",
    )
    ns = parser.parse_args(args)
    return _install_runtime(Path(ns.repo_root), json_out=bool(ns.json), runtime_only=runtime_only)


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

    # Ensure scripts_dir is temporarily on sys.path so proto.py can resolve its
    # sibling forge_lib package from the bundled runtime tree.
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
            # Remove scripts_dir from global sys.path after private loading?
            # Keep it only if proto's lazy imports (like guard_ops/report_ops) need it.
            # Actually proto's submodules load siblings relative to __file__, so
            # we can safely remove scripts_str from sys.path to avoid namespace leaks.
            try:
                sys.path.remove(scripts_str)
            except ValueError:
                pass


def main(argv: list[str] | None = None) -> int:
    """Invoke the bundled Agateon Forge CLI."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    # Pure-Python cross-platform host onboarding / runtime-only installer:
    #   forge install [--repo-root PATH] [--json]        (full non-destructive onboarding)
    #   forge init runtime [--repo-root PATH] [--json]   (runtime-only)
    leading_root, rest = _extract_leading_repo_root(raw_argv)
    if rest and rest[0] == "install":
        return _handle_install_command(rest[1:], leading_root, runtime_only=False)
    if len(rest) >= 2 and rest[0] == "init" and rest[1] == "runtime":
        return _handle_install_command(rest[2:], leading_root, runtime_only=True)

    # When run from a wheel outside a Forge checkout, default --repo-root to cwd
    # instead of site-packages/agateon_forge/.
    effective_argv = list(raw_argv)
    if not _has_repo_root_flag(effective_argv):
        if effective_argv and effective_argv[0] in ("-h", "--help", "--help-all"):
            pass
        elif not effective_argv:
            pass
        else:
            effective_argv = ["--repo-root", os.getcwd(), *effective_argv]

    proto_mod = _load_proto_module()
    return int(proto_mod.main(effective_argv))


if __name__ == "__main__":
    raise SystemExit(main())
