"""Explicit settlement adapter delegating to the sole authoritative driver-settle entrypoint."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from agateon_forge.runners.bridge import load_proto_module

AUTHORITATIVE_SETTLEMENT_ENTRYPOINT = "driver-settle"


def settle_via_driver_settle(
    repo_root: Path,
    *,
    result_file: str = ".tmp/worker-result.json",
    owner: str = "",
    expected_epoch: int | None = None,
    base_sha: str = "",
    goal_id: str | None = None,
    task_id: str | None = None,
    unit_mode: bool = False,
    no_verify: bool = False,
    no_push: bool = False,
    as_json: bool = False,
) -> int:
    """Route settlement to the existing bundled ``proto.py driver-settle`` implementation.

    This adapter never mutates leases, fencing epochs, task state, or Git commits
    itself; all authoritative state transitions remain inside ``driver-settle``
    (deliver-result -> verify-diff -> scoped staging -> commit -> CAS push).
    """
    proto_mod = load_proto_module()
    return int(
        proto_mod.cmd_driver_settle(
            Path(repo_root).resolve(),
            result_file=result_file,
            owner=owner,
            expected_epoch=expected_epoch,
            base_sha=base_sha,
            goal_id=goal_id,
            task_id=task_id,
            unit_mode=unit_mode,
            no_verify=no_verify,
            no_push=no_push,
            as_json=as_json,
        )
    )


def settlement_contract() -> dict[str, Any]:
    return {
        "authoritative_entrypoint": AUTHORITATIVE_SETTLEMENT_ENTRYPOINT,
        "composite_steps": [
            "deliver-result",
            "verify-diff",
            "scoped-staging",
            "commit",
            "non-force-cas-push",
        ],
        "alternate_mutation_paths": [],
        "preserves": [
            "leases",
            "fencing_epochs",
            "independent_review",
            "claimed_goal_revision",
            "git_cas",
        ],
        "default_repo_root": os.getcwd(),
    }


__all__ = [
    "AUTHORITATIVE_SETTLEMENT_ENTRYPOINT",
    "settle_via_driver_settle",
    "settlement_contract",
]
