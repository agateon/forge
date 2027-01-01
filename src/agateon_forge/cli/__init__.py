"""Thin CLI package facade re-exporting legacy ``agateon_forge.cli`` symbols."""

from __future__ import annotations

from agateon_forge.domain.entrypoints import (
    AGENTS_GITATTRIBUTES_CONTENT as _AGENTS_GITATTRIBUTES_CONTENT,
    DEFAULT_HOST_ENTRYPOINT_MD as _DEFAULT_HOST_ENTRYPOINT_MD,
    DEFAULT_PLAYBOOK_MD as _DEFAULT_PLAYBOOK_MD,
    DEFAULT_THIN_HOST_ENTRYPOINT_MD as _DEFAULT_THIN_HOST_ENTRYPOINT_MD,
    FORGE_POINTER_BEGIN,
    FORGE_POINTER_END,
    HOST_ENTRYPOINT_PATHS,
    MANAGED_EXTRA_FILES as _MANAGED_EXTRA_FILES,
    PROTOCOL_TOPICS as _PROTOCOL_TOPICS,
    PRUNABLE_MANAGED_DIRS as _PRUNABLE_MANAGED_DIRS,
    build_pointer_block as _build_pointer_block,
    merge_forge_pointer_block as _merge_forge_pointer_block,
    safe_relative_path as _safe_rel,
)
from agateon_forge.domain.paths import (
    extract_leading_repo_root as _extract_leading_repo_root,
    extract_repo_root_from_argv as _extract_repo_root_from_argv,
    has_repo_root_flag as _has_repo_root_flag,
)
from agateon_forge.domain.version import __version__
from agateon_forge.engine.installer import install_runtime as _install_runtime
from agateon_forge.engine.installer import install_thin as _install_thin
from agateon_forge.engine.installer import render_initial_config as _render_initial_config
from agateon_forge.gitops.attributes import ensure_agents_gitattributes as _ensure_agents_gitattributes
from agateon_forge.gitops.repository import detect_repo_mode as _detect_repo_mode
from agateon_forge.gitops.workflows import (
    _WORKFLOW_FORGE_REF_RE,
    _WORKFLOW_GATE_REF_RE,
    _WORKFLOW_INPUT_FORGE_REF_RE,
    update_ci_workflow_refs as _update_ci_workflow_refs,
)
from agateon_forge.runners.bridge import (
    load_private_module as _load_private_module,
    load_proto_module as _load_proto_module,
    load_schema_compat as _load_schema_compat,
    load_user_control_module as _load_user_control_module,
)
from agateon_forge.runners.builtin import (
    _run_connector,
    _run_hygiene,
    _run_loop,
    _run_proto,
    _run_proto_passthrough,
)
from agateon_forge.runners.version_guard import enforce_project_version_compat as _enforce_project_version_compat
from agateon_forge.store.config_store import default_config_fallback_json
from agateon_forge.store.coordination_store import (
    default_coordination_payload as _default_coordination_payload,
    find_active_goals_for_migration as _find_active_goals_for_migration,
    init_coordination_if_absent as _init_coordination_if_absent,
)
from agateon_forge.store.installation import (
    collect_managed_runtime_paths as _collect_managed_runtime_paths,
    is_verified_managed_file as _is_verified_managed_file,
    load_install_receipt_assets as _load_install_receipt_assets,
)
from agateon_forge.store.runtime_bundle import (
    get_runtime_dir,
    get_scripts_dir,
    load_manifest as _load_manifest,
    load_template_text as _load_template_text,
)

from .commands.control import (
    handle_pause_stop as _handle_pause_stop_command,
    handle_resume as _handle_resume_command,
    handle_revise as _handle_revise_command,
    handle_run as _handle_run_command,
    handle_user_status as _handle_user_status_command,
)
from .commands.knowledge import (
    handle_protocol as _handle_protocol_command,
    handle_setup_host as _handle_setup_host_command,
    handle_skill as _handle_skill_command,
)
from .commands.lifecycle import (
    handle_doctor as _handle_doctor_command,
    handle_install as _handle_install_command,
    handle_upgrade as _handle_upgrade_command,
    handle_vendor as _handle_vendor_command,
)
from .composition import main

__all__ = ["__version__", "get_runtime_dir", "get_scripts_dir", "main"]
