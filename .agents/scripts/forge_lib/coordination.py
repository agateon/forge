"""Unified authoritative state, v0.4.8 -> v0.5 migration, six-tuple trusted identity,
and authority obligation-inheritance guards for Forge v0.5+.

Thin backward-compatible facade re-exporting symbols from:
- coordination_digest
- coordination_evidence
- coordination_leases
- coordination_integration
- coordination_goals
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

if __package__:
    from . import state_store, coordination_digest, coordination_evidence, coordination_leases, coordination_integration, coordination_goals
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

    state_store = _load_sibling('state_store')
    coordination_digest = _load_sibling('coordination_digest')
    coordination_evidence = _load_sibling('coordination_evidence')
    coordination_leases = _load_sibling('coordination_leases')
    coordination_integration = _load_sibling('coordination_integration')
    coordination_goals = _load_sibling('coordination_goals')

# Re-exports from coordination_digest
COORDINATION_REL = coordination_digest.COORDINATION_REL
GOALS_DIR_REL = coordination_digest.GOALS_DIR_REL
LEGACY_CURRENT_REL = coordination_digest.LEGACY_CURRENT_REL
LEGACY_LOCK_REL = coordination_digest.LEGACY_LOCK_REL
AUTHORITATIVE_GOAL_FILENAMES = coordination_digest.AUTHORITATIVE_GOAL_FILENAMES
UNIFIED_GOAL_AUTHORITATIVE_RE = coordination_digest.UNIFIED_GOAL_AUTHORITATIVE_RE
EXPERIENTIAL_OBLIGATION_KINDS = coordination_digest.EXPERIENTIAL_OBLIGATION_KINDS
ALLOWED_REUSE_CHANGE_KINDS = coordination_digest.ALLOWED_REUSE_CHANGE_KINDS
OBLIGATION_ID_RE = coordination_digest.OBLIGATION_ID_RE
EXACT_OBLIGATION_ID_RE = coordination_digest.EXACT_OBLIGATION_ID_RE
BUILD_TEST_CONFIG_FILENAMES = coordination_digest.BUILD_TEST_CONFIG_FILENAMES
DEFAULT_SHARED_CONTRACT_PATHS = coordination_digest.DEFAULT_SHARED_CONTRACT_PATHS
_scope_glob_to_regex = coordination_digest._scope_glob_to_regex
_scope_path_matches = coordination_digest._scope_path_matches
_path_matches_any_scope = coordination_digest._path_matches_any_scope
_sha256_json = coordination_digest._sha256_json
_normalize_rel_path = coordination_digest._normalize_rel_path
is_unified_state = coordination_digest.is_unified_state
load_coordination = coordination_digest.load_coordination
resolve_active_goal_dir = coordination_digest.resolve_active_goal_dir
resolve_active_goal_rel = coordination_digest.resolve_active_goal_rel
is_authoritative_state_path = coordination_digest.is_authoritative_state_path
_detect_legacy_goal_id = coordination_digest._detect_legacy_goal_id
_MD_LINK_RE = coordination_digest._MD_LINK_RE
_adjust_migrated_markdown_links = coordination_digest._adjust_migrated_markdown_links
migrate_v048_to_v05 = coordination_digest.migrate_v048_to_v05
build_trusted_identity = coordination_digest.build_trusted_identity
_normalize_dep_digests = coordination_digest._normalize_dep_digests
compute_verification_input_digest = coordination_digest.compute_verification_input_digest
check_evidence_reuse_eligibility = coordination_digest.check_evidence_reuse_eligibility
_JS_TS_EXTS = coordination_digest._JS_TS_EXTS
_JS_RESOLVE_EXTS = coordination_digest._JS_RESOLVE_EXTS
_SHARED_HARNESS_FILENAMES = coordination_digest._SHARED_HARNESS_FILENAMES
_JS_IMPORT_RE = coordination_digest._JS_IMPORT_RE
_list_repo_files_at_ref = coordination_digest._list_repo_files_at_ref
_read_repo_file_at_ref = coordination_digest._read_repo_file_at_ref
_build_python_module_index = coordination_digest._build_python_module_index
_PY_FALLBACK_IMPORT_RE = coordination_digest._PY_FALLBACK_IMPORT_RE
_PY_FALLBACK_FROM_RE = coordination_digest._PY_FALLBACK_FROM_RE
_resolve_python_imports = coordination_digest._resolve_python_imports
_resolve_js_ts_imports = coordination_digest._resolve_js_ts_imports
_collect_ancestor_shared_files = coordination_digest._collect_ancestor_shared_files
extract_static_import_dependencies = coordination_digest.extract_static_import_dependencies
_git_output = coordination_digest._git_output
_CONTROLLER_TREE_EXACT = coordination_digest._CONTROLLER_TREE_EXACT
compute_repo_verification_input_digest = coordination_digest.compute_repo_verification_input_digest
compute_goal_obligation_digest = coordination_digest.compute_goal_obligation_digest
extract_authority_obligation_ids = coordination_digest.extract_authority_obligation_ids
verify_authority_obligation_inheritance = coordination_digest.verify_authority_obligation_inheritance

# Re-exports from coordination_evidence
CAPABILITY_PREDICATE_DIMENSIONS = coordination_evidence.CAPABILITY_PREDICATE_DIMENSIONS
VALID_PROBE_STATUSES = coordination_evidence.VALID_PROBE_STATUSES
VALID_HANDOFF_CHANNELS = coordination_evidence.VALID_HANDOFF_CHANNELS
RUN_HANDLES_DIR_REL = coordination_evidence.RUN_HANDLES_DIR_REL
FORBIDDEN_AUTO_PR_BRANCH_PREFIXES = coordination_evidence.FORBIDDEN_AUTO_PR_BRANCH_PREFIXES
ALLOWED_EXPLORATION_BRANCH_PREFIXES = coordination_evidence.ALLOWED_EXPLORATION_BRANCH_PREFIXES
UNRECOVERABLE_BLOCK_CATEGORIES = coordination_evidence.UNRECOVERABLE_BLOCK_CATEGORIES
_HEX_SHA256_RE = coordination_evidence._HEX_SHA256_RE
_HEX_COMMIT_RE = coordination_evidence._HEX_COMMIT_RE
_utc_now_iso = coordination_evidence._utc_now_iso
_extract_participant_probes = coordination_evidence._extract_participant_probes
_normalize_required_predicates = coordination_evidence._normalize_required_predicates
admit_capability_ensemble = coordination_evidence.admit_capability_ensemble
_resolve_external_artifact_path = coordination_evidence._resolve_external_artifact_path
verify_evidence_artifact = coordination_evidence.verify_evidence_artifact
_safe_handle_id = coordination_evidence._safe_handle_id
validate_exploration_branch = coordination_evidence.validate_exploration_branch
record_run_handle = coordination_evidence.record_run_handle
load_run_handles = coordination_evidence.load_run_handles
evaluate_adaptive_circuit_breaker = coordination_evidence.evaluate_adaptive_circuit_breaker

# Re-exports from coordination_leases
_parse_iso_utc = coordination_leases._parse_iso_utc
_format_iso_utc = coordination_leases._format_iso_utc
_ensure_coord_defaults = coordination_leases._ensure_coord_defaults
save_coordination = coordination_leases.save_coordination
_lease_state = coordination_leases._lease_state
_lease_expires_at = coordination_leases._lease_expires_at
_is_lease_expired = coordination_leases._is_lease_expired
_is_lease_active = coordination_leases._is_lease_active
_prune_expired_resources = coordination_leases._prune_expired_resources
_resolve_default_goal_id = coordination_leases._resolve_default_goal_id
read_lock_view = coordination_leases.read_lock_view
write_unified_lock = coordination_leases.write_unified_lock
normalize_artifact_deps = coordination_leases.normalize_artifact_deps
artifact_registry_key = coordination_leases.artifact_registry_key
detect_dag_cycles = coordination_leases.detect_dag_cycles
_load_goal_tasks_lightweight = coordination_leases._load_goal_tasks_lightweight
check_artifact_deps_ready = coordination_leases.check_artifact_deps_ready
publish_artifact = coordination_leases.publish_artifact
invalidate_artifact = coordination_leases.invalidate_artifact
_git_run = coordination_leases._git_run
_git_ensure_identity = coordination_leases._git_ensure_identity
_sync_local_after_remote_cas = coordination_leases._sync_local_after_remote_cas
claim_work_unit = coordination_leases.claim_work_unit
release_work_unit = coordination_leases.release_work_unit
renew_work_unit_lease = coordination_leases.renew_work_unit_lease
seal_work_unit = coordination_leases.seal_work_unit
bump_plan_revision = coordination_leases.bump_plan_revision

# Re-exports from coordination_integration
_COORDINATION_CHURN_RE = coordination_integration._COORDINATION_CHURN_RE
DEFAULT_PRIORITY_AFTER_RETRIES = coordination_integration.DEFAULT_PRIORITY_AFTER_RETRIES
DEFAULT_DEGRADATION_THRESHOLD = coordination_integration.DEFAULT_DEGRADATION_THRESHOLD
_is_coordination_churn_path = coordination_integration._is_coordination_churn_path
_normalize_str_list = coordination_integration._normalize_str_list
classify_integration_conflict = coordination_integration.classify_integration_conflict
_record_conflict_and_maybe_degrade = coordination_integration._record_conflict_and_maybe_degrade
record_integration_conflict = coordination_integration.record_integration_conflict
_find_queue_index = coordination_integration._find_queue_index
_upsert_queue_entry = coordination_integration._upsert_queue_entry
_remove_queue_entry = coordination_integration._remove_queue_entry
check_fair_cas_turn = coordination_integration.check_fair_cas_turn
enqueue_fair_cas_waiter = coordination_integration.enqueue_fair_cas_waiter
_reconcile_committed_tx_lease = coordination_integration._reconcile_committed_tx_lease
confirm_committed_tx = coordination_integration.confirm_committed_tx
integrate_work_unit = coordination_integration.integrate_work_unit
preserve_worker_commit = coordination_integration.preserve_worker_commit
stage_scoped_worktree_paths = coordination_integration.stage_scoped_worktree_paths
reverify_and_integrate_unit = coordination_integration.reverify_and_integrate_unit
_scopes_overlap = coordination_integration._scopes_overlap
are_task_scopes_disjoint = coordination_integration.are_task_scopes_disjoint
recommend_execution_mode = coordination_integration.recommend_execution_mode

# Re-exports from coordination_goals
VALID_GOAL_STATUSES = coordination_goals.VALID_GOAL_STATUSES
ACCEPTED_RELEASE_VERDICTS = coordination_goals.ACCEPTED_RELEASE_VERDICTS
FAILED_RELEASE_VERDICTS = coordination_goals.FAILED_RELEASE_VERDICTS
_dedupe_str_list = coordination_goals._dedupe_str_list
register_goal = coordination_goals.register_goal
record_umbrella_acceptance = coordination_goals.record_umbrella_acceptance
decide_next_multigoal = coordination_goals.decide_next_multigoal
select_next_multigoal_work = coordination_goals.select_next_multigoal_work
_read_json_dict = coordination_goals._read_json_dict
_inspect_goal_acceptance = coordination_goals._inspect_goal_acceptance
_sha_matches = coordination_goals._sha_matches
evaluate_umbrella_acceptance = coordination_goals.evaluate_umbrella_acceptance
_git_is_ancestor = coordination_goals._git_is_ancestor
check_release_piggyback = coordination_goals.check_release_piggyback
prepare_clean_release_candidate = coordination_goals.prepare_clean_release_candidate

class _FacadeProxy:
    def __init__(self, ns: dict[str, Any]) -> None:
        self._ns = ns
    def __getattr__(self, name: str) -> Any:
        return self._ns[name]

_SELF = sys.modules.get(__name__) or _FacadeProxy(globals())
coordination_digest.bind_facade(_SELF)
coordination_evidence.bind_facade(_SELF)
coordination_leases.bind_facade(_SELF)
coordination_integration.bind_facade(_SELF)
coordination_goals.bind_facade(_SELF)

pause_goal = coordination_goals.pause_goal
resume_goal = coordination_goals.resume_goal
