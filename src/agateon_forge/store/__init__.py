"""Store layer: local filesystem state, bundled assets, and install receipts.

May import ``domain`` only. All higher layers persist and load project state
through this layer rather than reaching into filesystem paths directly.
"""

from __future__ import annotations

from .atomic import (
    AtomicWriteError,
    LedgerLockTimeout,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    file_lock,
)
from .config_store import (
    default_config_fallback_json,
    load_config_dict,
    write_config_json,
)
from .coordination_store import (
    CoordinationCorruptError,
    default_coordination_payload,
    find_active_goals_for_migration,
    init_coordination_if_absent,
)
from .ledger import (
    AtomicLedger,
    LedgerCorruptionError,
    LedgerError,
    LedgerMissingError,
)
from .installation import (
    collect_managed_runtime_paths,
    is_verified_managed_file,
    load_install_receipt_assets,
    sha256_bytes,
    sha256_file,
)
from .runtime_bundle import (
    get_runtime_dir,
    get_scripts_dir,
    load_manifest,
    load_template_text,
)

__all__ = [
    "AtomicLedger",
    "AtomicWriteError",
    "CoordinationCorruptError",
    "LedgerCorruptionError",
    "LedgerError",
    "LedgerLockTimeout",
    "LedgerMissingError",
    "atomic_write_bytes",
    "atomic_write_json",
    "atomic_write_text",
    "collect_managed_runtime_paths",
    "default_config_fallback_json",
    "default_coordination_payload",
    "file_lock",
    "find_active_goals_for_migration",
    "get_runtime_dir",
    "get_scripts_dir",
    "init_coordination_if_absent",
    "is_verified_managed_file",
    "load_config_dict",
    "load_install_receipt_assets",
    "load_manifest",
    "load_template_text",
    "sha256_bytes",
    "sha256_file",
    "write_config_json",
]
