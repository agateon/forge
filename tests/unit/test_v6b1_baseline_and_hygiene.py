"""V6B1-C1 regression tests: modularization redlines, LF fidelity, Windows verify_cmd, opencode/dsh discovery, RELEASE_POLICY."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "runtime" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "src"))

from agateon_forge import cli as forge_cli  # noqa: E402
from forge_lib import loop_helpers, verify_signals  # noqa: E402


def test_v6b1_c1_hard_redlines_2000_loc_and_skill_size() -> None:
    # contract: V6B1-C1
    """Every runtime/scripts/**/*.py stays <= 2,000 lines and SKILL.md does not bloat beyond 12,004 bytes."""
    for py_file in sorted((REPO_ROOT / "runtime" / "scripts").rglob("*.py")):
        lines = len(py_file.read_text(encoding="utf-8").splitlines())
        assert lines <= 2000, f"{py_file.relative_to(REPO_ROOT)} has {lines} lines (> 2000 redline)"
    skill_bytes = (REPO_ROOT / "runtime" / "skills" / "autodev-protocol" / "SKILL.md").stat().st_size
    assert skill_bytes <= 12004, f"SKILL.md bloated to {skill_bytes} bytes (> 12004)"


def test_v6b1_c1_manifest_registers_loop_helpers() -> None:
    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    srcs = {a["src"] for a in manifest.get("runtime_assets", [])}
    assert "runtime/scripts/forge_lib/loop_helpers.py" in srcs


def test_v6b1_c1_agents_gitattributes_enforces_lf_locally(tmp_path: Path) -> None:
    changed = forge_cli._ensure_agents_gitattributes(tmp_path)
    assert changed is True
    ga = tmp_path / ".agents" / ".gitattributes"
    assert ga.is_file()
    raw = ga.read_bytes()
    assert b"\r\n" not in raw
    text = raw.decode("utf-8")
    assert "*.json text eol=lf" in text
    assert "*.jsonl text eol=lf" in text
    # Idempotent on second call
    assert forge_cli._ensure_agents_gitattributes(tmp_path) is False


def test_v6b1_c1_verify_cmd_normalization_across_windows_quotes() -> None:
    a = r'cmake --build build\release --target "qtcalc_tests"'
    b = r'cmake --build build/release   --target \"qtcalc_tests\"'
    c = r'cmake --build build/debug --target "qtcalc_tests"'
    assert verify_signals.normalize_verify_cmd_for_match(a) == verify_signals.normalize_verify_cmd_for_match(b)
    assert verify_signals.normalize_verify_cmd_for_match(a) != verify_signals.normalize_verify_cmd_for_match(c)


def test_v6b1_c1_opencode_jsonc_and_auth_propagated_in_isolated_home() -> None:
    assert (".config", "opencode", "opencode.jsonc") in verify_signals._HARNESS_NON_CREDENTIAL_CONFIG_PATHS
    assert (".local", "share", "opencode", "auth.json") in verify_signals._HARNESS_AUTH_CONFIG_PATHS


def test_v6b1_c1_discover_harness_binary_windows_opencode_and_dsh(tmp_path: Path) -> None:
    local_app = tmp_path / "LocalAppData"
    oc_exe = local_app / "OpenCode" / "opencode.exe"
    oc_exe.parent.mkdir(parents=True)
    oc_exe.write_bytes(b"MZ")

    found_oc = loop_helpers.discover_harness_binary(
        "opencode",
        which_fn=lambda _name: None,
        env={"LOCALAPPDATA": str(local_app), "USERPROFILE": str(tmp_path)},
        is_windows_fn=lambda: True,
    )
    assert found_oc == str(oc_exe)

    # dsh alias deepseek-harness
    found_dsh = loop_helpers.discover_harness_binary(
        "dsh",
        which_fn=lambda name: "/usr/local/bin/deepseek-harness" if name == "deepseek-harness" else None,
        env={"HOME": str(tmp_path)},
        is_windows_fn=lambda: False,
    )
    assert found_dsh == "/usr/local/bin/deepseek-harness"


def test_v6b1_c1_release_policy_aligned_with_prerelease_tooling() -> None:
    rp = (REPO_ROOT / "RELEASE_POLICY.md").read_text(encoding="utf-8")
    assert "not yet implemented" not in rp
    assert "MAJOR.MINOR.PATCH-(alpha|beta|rc).N" in rp
