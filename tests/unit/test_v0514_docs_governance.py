"""Unit tests for V514-C4 & V514-C5: unified docs governance, packaging/onboarding coverage, research index layering, and release promotion contract."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


# contract: V514-C4
def test_v0514_c4_top_level_docs_use_unified_goals_layout() -> None:
    docs = (
        ("README.md", REPO_ROOT / "README.md"),
        ("README.zh-CN.md", REPO_ROOT / "README.zh-CN.md"),
        ("docs/ADOPTION-GUIDE.md", REPO_ROOT / "docs" / "ADOPTION-GUIDE.md"),
    )
    for label, path in docs:
        text = path.read_text(encoding="utf-8")
        assert ".agents/goals/" in text, f"{label} must document unified .agents/goals/ layout"
        assert ".agents/current/GOAL.md" not in text, (
            f"{label} must not reference legacy .agents/current/GOAL.md as an active authoring path"
        )
        # Any remaining mention of .agents/current/ must be explicitly scoped to upgrade/migration/legacy compatibility
        for lineno, line in enumerate(text.splitlines(), start=1):
            if ".agents/current/" in line:
                lower = line.lower()
                assert any(
                    tok in lower or tok in line
                    for tok in ("legacy", "upgrade", "migration", "存量", "升级", "迁移", "旧版")
                ), f"{label}:{lineno} mentions .agents/current/ outside upgrade/legacy compatibility context"


# contract: V514-C4
def test_v0514_c4_docs_cover_packaging_offline_guard_and_status_onboarding() -> None:
    docs = (
        ("README.md", REPO_ROOT / "README.md"),
        ("README.zh-CN.md", REPO_ROOT / "README.zh-CN.md"),
        ("docs/ADOPTION-GUIDE.md", REPO_ROOT / "docs" / "ADOPTION-GUIDE.md"),
    )
    for label, path in docs:
        text = path.read_text(encoding="utf-8")
        for token in (
            "agateon-forge",
            "pipx",
            "uvx",
            "--offline",
            "--expected-manifest-sha256",
            "SHA256SUMS.txt",
            "forge guard",
            "forge status --brief",
            "forge status --html",
        ):
            assert token in text, f"{label} missing required onboarding/packaging token: {token}"


# contract: V514-C4
def test_v0514_c4_docs_avoid_brittle_hardcoded_counts() -> None:
    brittle_patterns = (
        re.compile(r"\b\d+\s+(?:runtime\s+assets?|unit\s+tests?|tests?|files?|scripts?|lines?\s+of\s+code)\b", re.IGNORECASE),
        re.compile(r"\d+\s*(?:个\s*(?:运行资产|运行时资产|资产|测试|单元测试|文件|脚本)|行\s*(?:代码|脚本))"),
    )
    docs = (
        ("README.md", REPO_ROOT / "README.md"),
        ("README.zh-CN.md", REPO_ROOT / "README.zh-CN.md"),
        ("docs/ADOPTION-GUIDE.md", REPO_ROOT / "docs" / "ADOPTION-GUIDE.md"),
    )
    for label, path in docs:
        text = path.read_text(encoding="utf-8")
        for pattern in brittle_patterns:
            match = pattern.search(text)
            assert match is None, f"{label} contains brittle hardcoded count: {match.group(0)!r}"


# contract: V514-C4
def test_v0514_c4_research_index_layers_current_vs_historical_and_links_resolve() -> None:
    index_path = REPO_ROOT / "docs" / "research" / "README.md"
    text = index_path.read_text(encoding="utf-8")

    assert "## Current Authoritative Baseline" in text
    assert "## Historical Version Archives" in text

    current_idx = text.index("## Current Authoritative Baseline")
    historical_idx = text.index("## Historical Version Archives")
    assert current_idx < historical_idx

    current_section = text[current_idx:historical_idx]
    historical_section = text[historical_idx:]

    # Unified v0.5 design must live in Current Authoritative Baseline; v0.4.x baselines live in Historical Archives
    assert "v0.5-unified-product-architecture.md" in current_section
    assert "v0.4-product-architecture.md" not in current_section
    assert "v0.4.5-unified-runtime-architecture.md" not in current_section
    assert "v0.4-product-architecture.md" in historical_section
    assert "v0.4.5-unified-runtime-architecture.md" in historical_section
    assert "v0.3-product-baseline.md" in historical_section

    # Every relative markdown link in docs/research/README.md must resolve to an existing file
    for target in re.findall(r"\]\(([^)]+)\)", text):
        if target.startswith(("http://", "https://", "#")):
            continue
        clean_target = target.split("#", 1)[0]
        resolved = (index_path.parent / clean_target).resolve()
        assert resolved.exists(), f"Broken link in docs/research/README.md: {target}"


# contract: V514-C5
@pytest.mark.controller_sync
def test_v0514_c5_version_consistency_and_promotion_invariants() -> None:
    version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.\d+)?", version), f"Invalid VERSION format: {version!r}"

    # scripts/bump_version.py check must always pass cleanly
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "bump_version.py"), "check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"bump_version.py check failed: {proc.stdout}\n{proc.stderr}"

    # Once promoted to v0.5.14+, enforce byte-for-byte runtime -> .agents sync and unified root config
    if tuple(int(p) for p in version.split("-", 1)[0].split(".")) >= (0, 5, 14):
        manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
        for entry in manifest.get("runtime_assets", []):
            src = REPO_ROOT / entry["src"]
            dst = REPO_ROOT / entry["dst"]
            assert src.read_bytes() == dst.read_bytes(), f"Runtime asset drift after promotion: {entry['dst']}"

        root_cfg = json.loads((REPO_ROOT / ".agents" / "config.json").read_text(encoding="utf-8"))
        proto_cfg = root_cfg["protocol"]
        assert proto_cfg["state_files_prefix"] == ".agents/goals/"
        assert ".agents/goals/*/GOAL.md" in proto_cfg["protected_docs"]
        assert ".agents/goals/*/ACCEPTANCE.json" in proto_cfg["protected_docs"]


# contract: V6B1G1-C2
def test_v6b1g1_c2_upgrade_entrypoints_drift_free_and_zero_orphan_research_docs() -> None:
    """V6B1G1-C2: no stale alpha version drift or brittle script/line counts, Thin-Repo upgrade documented, 0 orphan research docs."""
    docs = (
        ("README.md", REPO_ROOT / "README.md"),
        ("README.zh-CN.md", REPO_ROOT / "README.zh-CN.md"),
        ("docs/ADOPTION-GUIDE.md", REPO_ROOT / "docs" / "ADOPTION-GUIDE.md"),
    )
    stale_tokens = ("0.6.0-alpha.1", "0.6.0-alpha.2", "30+ 份运行时脚本", "20-line Thin-Repo")
    for label, path in docs:
        text = path.read_text(encoding="utf-8")
        assert "forge upgrade --to-thin" in text, f"{label} must document Thin-Repo migration (`forge upgrade --to-thin`)"
        for tok in stale_tokens:
            assert tok not in text, f"{label} contains stale or brittle drift token: {tok!r}"

    # Every file in docs/research/ (except README.md itself) must be indexed in docs/research/README.md
    research_dir = REPO_ROOT / "docs" / "research"
    index_text = (research_dir / "README.md").read_text(encoding="utf-8")
    unindexed = [
        p.name
        for p in sorted(research_dir.iterdir())
        if p.is_file() and p.name != "README.md" and p.name not in index_text
    ]
    assert unindexed == [], f"Unindexed files in docs/research/: {unindexed}"
