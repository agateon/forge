"""Unit tests for Goal V513-C3: SKILL.md <=15KB progressive entrypoint & dual-layer CLI."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_PATH = REPO_ROOT / "runtime/scripts/proto.py"
CLI_ROUTER_PATH = REPO_ROOT / "runtime/scripts/forge_lib/cli_router.py"
SKILL_MD_PATH = REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md"

EXPECTED_PRIMARY = (
    "init",
    "guard",
    "goal",
    "run",
    "status",
    "verify",
    "release",
    "archive",
)


def _run_proto(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PROTO_PATH), *args],
        cwd=str(cwd or REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )


# contract: V513-C3
def test_skill_md_is_under_15kb_and_progressive() -> None:
    raw = SKILL_MD_PATH.read_bytes()
    assert len(raw) <= 15360, f"SKILL.md exceeds 15KB limit: {len(raw)} bytes"
    text = raw.decode("utf-8")

    # Progressive disclosure & dual-layer CLI documentation
    for cmd in EXPECTED_PRIMARY:
        assert f"`{cmd}`" in text, f"SKILL.md missing primary command {cmd!r}"
    assert "internal <subcommand>" in text
    assert ".agents/PROTOCOL.md" in text
    assert ".agents/adapters/README.md" in text
    assert ".agents/RELEASE-ACCEPTANCE.md" in text

    # No stale legacy paths or external repo dependencies
    for forbidden in (
        "ADOPTION-GUIDE.md",
        ".agents/lock.json",
        ".agents/current/",
        "/tmp/commit_msg.txt",
        "agateon",
        "Agateon",
    ):
        assert forbidden not in text, f"Forbidden token {forbidden!r} found in SKILL.md"


# contract: V513-C3
def test_default_help_shows_exactly_8_primary_commands() -> None:
    res = _run_proto("--help")
    assert res.returncode == 0, res.stderr
    assert "AutoDev Protocol deterministic FSM CLI" in res.stdout
    assert "primary commands:" in res.stdout
    assert "internal --help" in res.stdout

    # Parse lines under "primary commands:" until blank line
    lines = res.stdout.splitlines()
    idx = lines.index("primary commands:") + 1
    listed_cmds: list[str] = []
    while idx < len(lines) and lines[idx].strip():
        listed_cmds.append(lines[idx].strip().split()[0])
        idx += 1

    assert len(listed_cmds) <= 8, f"Expected <=8 primary commands, got {len(listed_cmds)}: {listed_cmds}"
    assert tuple(listed_cmds) == EXPECTED_PRIMARY


# contract: V513-C3
def test_internal_help_and_help_all_expose_primitives() -> None:
    ih = _run_proto("internal", "--help")
    assert ih.returncode == 0, ih.stderr
    for primitive in ("lock", "unlock", "driver-begin", "driver-settle", "deliver-result", "claim-unit", "migrate-v05"):
        assert primitive in ih.stdout, f"Missing {primitive!r} in internal --help"

    ha = _run_proto("--help-all")
    assert ha.returncode == 0, ha.stderr
    assert "primary commands:" in ha.stdout
    assert "AutoDev Protocol low-level internal & legacy commands:" in ha.stdout

    bad_internal = _run_proto("internal", "nonexistent-subcmd")
    assert bad_internal.returncode == 2
    assert "Unknown internal subcommand" in bad_internal.stderr


# contract: V513-C3
def test_group_help_and_unknown_action_handling() -> None:
    for group in ("init", "goal", "run", "verify", "release"):
        gh = _run_proto(group, "--help")
        assert gh.returncode == 0, f"{group} --help failed: {gh.stderr}"
        assert f"actions for `{group}`:" in gh.stdout

        bad = _run_proto(group, "no-such-action")
        assert bad.returncode == 2
        assert "Unknown action" in bad.stderr

    guard_help = _run_proto("guard", "--help")
    assert guard_help.returncode == 0, guard_help.stderr
    assert "Stateless lightweight guard" in guard_help.stdout
    assert "init" in guard_help.stdout and "verify" in guard_help.stdout and "check" in guard_help.stdout


# contract: V513-C3
@pytest.mark.parametrize(
    ("primary_args", "internal_args", "legacy_args"),
    [
        (
            ("verify", "check", "--json"),
            ("internal", "check", "--json"),
            ("check", "--json"),
        ),
        (
            ("init", "authority", "--json"),
            ("internal", "inspect-authority", "--json"),
            ("inspect-authority", "--json"),
        ),
        (
            ("run", "decide", "--json"),
            ("internal", "project-decide", "--json"),
            ("project-decide", "--json"),
        ),
    ],
)
def test_dual_layer_cli_identical_json_and_exit_code(
    primary_args: tuple[str, ...],
    internal_args: tuple[str, ...],
    legacy_args: tuple[str, ...],
) -> None:
    p_res = _run_proto("--repo-root", str(REPO_ROOT), *primary_args)
    i_res = _run_proto("--repo-root", str(REPO_ROOT), *internal_args)
    l_res = _run_proto("--repo-root", str(REPO_ROOT), *legacy_args)

    assert p_res.returncode == l_res.returncode, f"Exit code mismatch: primary={p_res.returncode}, legacy={l_res.returncode}"
    assert i_res.returncode == l_res.returncode, f"Exit code mismatch: internal={i_res.returncode}, legacy={l_res.returncode}"

    p_json = json.loads(p_res.stdout)
    i_json = json.loads(i_res.stdout)
    l_json = json.loads(l_res.stdout)
    assert p_json == l_json
    assert i_json == l_json


# contract: V513-C3
def test_internal_classify_failure_and_status_parity() -> None:
    legacy = _run_proto(
        "--repo-root", str(REPO_ROOT),
        "classify-failure", "--message", "rate limit exceeded", "--exit-code", "1", "--json",
    )
    internal = _run_proto(
        "--repo-root", str(REPO_ROOT),
        "internal", "classify-failure", "--message", "rate limit exceeded", "--exit-code", "1", "--json",
    )
    assert legacy.returncode == internal.returncode == 0
    assert json.loads(legacy.stdout) == json.loads(internal.stdout)

    st_legacy = _run_proto("--repo-root", str(REPO_ROOT), "status", "--json")
    st_internal = _run_proto("--repo-root", str(REPO_ROOT), "internal", "status", "--json")
    assert st_legacy.returncode == st_internal.returncode
    assert json.loads(st_legacy.stdout) == json.loads(st_internal.stdout)


# contract: V513-C3
def test_cli_line_budgets_and_stdlib_only() -> None:
    proto_lines = len(PROTO_PATH.read_text(encoding="utf-8").splitlines())
    router_lines = len(CLI_ROUTER_PATH.read_text(encoding="utf-8").splitlines())
    assert proto_lines <= 800, f"proto.py too long: {proto_lines} lines"
    assert router_lines <= 2000, f"cli_router.py too long: {router_lines} lines"

    stdlib = sys.stdlib_module_names
    local_mods = {p.stem for p in (REPO_ROOT / "runtime/scripts/forge_lib").glob("*.py")} | {"forge_lib", "proto", "agateon_forge"}
    for py_file in (REPO_ROOT / "runtime").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in stdlib or top in local_mods, f"Non-stdlib import {top!r} in {py_file}"
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0 or not node.module:
                    continue
                top = node.module.split(".")[0]
                assert top in stdlib or top in local_mods, f"Non-stdlib import {top!r} in {py_file}"
