#!/usr/bin/env python3
"""Contract tests for V517-C4 (real bundler E2E evidence & adoption benchmark),
V517-C5 (CLI Ready/CI/capability diagnostics & onboarding docs),
and V517-C6 (release redlines & contract guards).
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))


# contract: V517-C4
def test_v517_c4_evidence_document_records_real_esbuild_and_benchmark() -> None:
    """Evidence document records real esbuild artifact sizes/threshold, factual Harness matrix, and v0.5.16 comparison."""
    doc = REPO_ROOT / "docs/research/v0.5.17-harness-and-adoption-evidence.md"
    assert doc.is_file()
    text = doc.read_text(encoding="utf-8")
    assert "esbuild 0.28.2" in text
    assert "dist/bundle.js" in text
    assert "3517" in text
    assert "2048" in text
    assert "41" in text
    assert "v0.5.16" in text
    assert "12,089" in text
    assert "1,990" in text
    assert "opencode" in text
    assert "pi" in text
    assert "Not pre-installed" in text


# contract: V517-C4
def test_v517_c4_real_budget_gate_rejects_oversized_and_passes_lean(tmp_path: Path) -> None:
    """Deterministic artifact-budget gate verifies discover -> block -> fix -> pass via verify_signals."""
    from forge_lib import verify_signals

    dist = tmp_path / "dist"
    dist.mkdir()
    bundle = dist / "bundle.js"
    bundle.write_text("x" * 3517, encoding="utf-8")

    check_cmd = (
        f"python3 -c \"import os, sys; sz=os.path.getsize('{bundle}'); "
        "print(f'WARN: bundle dist/bundle.js ({sz} bytes) exceeds 2048-byte budget') if sz > 2048 else None; "
        "sys.exit(1 if sz > 2048 else 0)\""
    )
    res_block, failed_block = verify_signals.run_invariant_cmds(
        tmp_path,
        [check_cmd],
        list(verify_signals.DEFAULT_VERIFY_WARNING_PATTERNS),
        [],
        timeout_seconds=15,
    )
    assert failed_block is True
    assert res_block[0]["exit_code"] == 1
    assert any("exceeds 2048-byte budget" in w for w in res_block[0]["warnings_detected"])

    bundle.write_text("x" * 41, encoding="utf-8")
    res_pass, failed_pass = verify_signals.run_invariant_cmds(
        tmp_path,
        [check_cmd],
        list(verify_signals.DEFAULT_VERIFY_WARNING_PATTERNS),
        [],
        timeout_seconds=15,
    )
    assert failed_pass is False
    assert res_pass[0]["exit_code"] == 0
    assert res_pass[0]["warnings_detected"] == []


# contract: V517-C5
# contract: V517-C6
def test_v517_c5_c6_release_redlines_and_stdlib_invariants() -> None:
    """Verify V517-C5/C6 structural invariants across SKILL.md, auto_exec.py, verify_signals.py, and guard_ops.py."""
    skill_rt = REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md"
    assert skill_rt.stat().st_size <= 12089

    ae_lines = sum(1 for _ in (REPO_ROOT / "runtime/scripts/forge_lib/auto_exec.py").open(encoding="utf-8"))
    assert ae_lines <= 2000

    manifest = json.loads((REPO_ROOT / "runtime/manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["runtime_assets"]) >= 40

    for rel in ("runtime/scripts/forge_lib/verify_signals.py", "runtime/scripts/forge_lib/guard_ops.py"):
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
        top_mods = {
            n.module.split(".")[0]
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and n.module and n.level == 0
        } | {
            a.name.split(".")[0]
            for n in ast.walk(tree)
            if isinstance(n, ast.Import)
            for a in n.names
        }
        non_stdlib = sorted(top_mods - sys.stdlib_module_names)
        assert not non_stdlib, f"{rel} has non-stdlib imports: {non_stdlib}"
