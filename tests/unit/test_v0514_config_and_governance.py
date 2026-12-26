# contract: V514-C1
"""Regression tests for Goal V514-C1: unified-layout config drift prevention."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import config_policy, fsm_ops  # noqa: E402


REQUIRED_UNIFIED_PROTECTED_DOCS = (
    ".agents/goals/*/GOAL.md",
    ".agents/goals/*/ACCEPTANCE.json",
)


@pytest.mark.fast
@pytest.mark.contract
def test_default_config_and_template_enforce_unified_layout() -> None:
    # contract: V514-C1
    default_proto = config_policy.DEFAULT_CONFIG["protocol"]
    for doc in REQUIRED_UNIFIED_PROTECTED_DOCS:
        assert doc in default_proto["protected_docs"], f"Missing {doc} in DEFAULT_CONFIG.protocol.protected_docs"
    assert default_proto["state_files_prefix"] == ".agents/goals/"

    tpl_path = REPO_ROOT / "templates" / ".agents" / "config.json"
    tpl_cfg = json.loads(tpl_path.read_text(encoding="utf-8"))
    expected_tpl = config_policy.build_default_config()
    expected_tpl["protocol"]["protected_docs"] = [
        p for p in expected_tpl["protocol"]["protected_docs"] if not p.startswith(".agents/current/")
    ]
    assert tpl_cfg == expected_tpl, (
        "templates/.agents/config.json drifted from config_policy.DEFAULT_CONFIG"
    )


@pytest.mark.fast
@pytest.mark.contract
def test_unified_layout_protected_docs_glob_matching_and_load_config(tmp_path: Path) -> None:
    # contract: V514-C1
    agents_dir = tmp_path / ".agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "config.json").write_text(
        config_policy.render_default_config_json(project_name="UnifiedHost"),
        encoding="utf-8",
    )

    loaded = config_policy.load_config(tmp_path)
    proto_cfg = loaded["protocol"]
    assert proto_cfg["state_files_prefix"] == ".agents/goals/"
    for doc in REQUIRED_UNIFIED_PROTECTED_DOCS:
        assert doc in proto_cfg["protected_docs"]

    assert fsm_ops._is_protected_doc(".agents/goals/V514/GOAL.md", proto_cfg["protected_docs"])
    assert fsm_ops._is_protected_doc(".agents/goals/V514/ACCEPTANCE.json", proto_cfg["protected_docs"])
    assert not fsm_ops._is_protected_doc(".agents/goals/V514/TASKS.yaml", proto_cfg["protected_docs"])


@pytest.mark.fast
@pytest.mark.contract
def test_root_repo_config_matches_unified_layout_when_controller_synced() -> None:
    # contract: V514-C1
    runtime_cp = (REPO_ROOT / "runtime" / "scripts" / "forge_lib" / "config_policy.py").read_bytes()
    installed_cp = (REPO_ROOT / ".agents" / "scripts" / "forge_lib" / "config_policy.py").read_bytes()
    if runtime_cp != installed_cp:
        # Prior to T999 promotion, runtime/ has the new DEFAULT_CONFIG while root .agents/ is frozen.
        return

    root_cfg = json.loads((REPO_ROOT / ".agents" / "config.json").read_text(encoding="utf-8"))
    proto_cfg = root_cfg["protocol"]
    for doc in REQUIRED_UNIFIED_PROTECTED_DOCS:
        assert doc in proto_cfg["protected_docs"], (
            f"Root .agents/config.json missing {doc} after controller sync"
        )
    assert proto_cfg["state_files_prefix"] == ".agents/goals/", (
        f"Root .agents/config.json state_files_prefix must be '.agents/goals/', got {proto_cfg['state_files_prefix']!r}"
    )
