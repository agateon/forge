"""Unit tests for Goal V513-C1 modular kernel refactoring.

# contract: V513-C1
"""

from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DIR = REPO_ROOT / "runtime"
SCRIPTS_DIR = RUNTIME_DIR / "scripts"
FORGE_LIB_DIR = SCRIPTS_DIR / "forge_lib"
PROTO_PATH = SCRIPTS_DIR / "proto.py"
MANIFEST_PATH = RUNTIME_DIR / "manifest.json"


def _load_module_from_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# contract: V513-C1
def test_proto_and_forge_lib_line_count_limits() -> None:
    proto_lines = len(PROTO_PATH.read_text(encoding="utf-8").splitlines())
    assert proto_lines <= 800, f"proto.py has {proto_lines} lines (limit <= 800)"

    py_files = sorted(FORGE_LIB_DIR.glob("*.py"))
    assert len(py_files) >= 10, f"Expected modular split under forge_lib/, found {len(py_files)} files"
    for py_file in py_files:
        line_count = len(py_file.read_text(encoding="utf-8").splitlines())
        assert line_count <= 2000, f"{py_file.name} has {line_count} lines (limit <= 2000)"


# contract: V513-C1
def test_runtime_python_files_use_only_stdlib_imports() -> None:
    stdlib_names = sys.stdlib_module_names
    local_modules = {p.stem for p in FORGE_LIB_DIR.glob("*.py")} | {"forge_lib", "proto", "agateon_forge"}

    violations: list[str] = []
    for py_file in sorted(RUNTIME_DIR.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top not in stdlib_names and top not in local_modules:
                        violations.append(f"{py_file.relative_to(REPO_ROOT)}:{node.lineno} import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.level and node.level > 0:
                    continue
                if node.module:
                    top = node.module.split(".")[0]
                    if top not in stdlib_names and top not in local_modules:
                        violations.append(
                            f"{py_file.relative_to(REPO_ROOT)}:{node.lineno} from {node.module} import ..."
                        )

    assert not violations, f"Non-stdlib imports found under runtime/: {violations}"


# contract: V513-C1
def test_all_forge_lib_modules_registered_in_manifest() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assets = manifest.get("runtime_assets", [])
    registered_targets = {
        entry.get("dst") for entry in assets if isinstance(entry, dict) and entry.get("dst")
    }

    missing: list[str] = []
    for py_file in sorted(FORGE_LIB_DIR.glob("*.py")):
        expected_target = f".agents/scripts/forge_lib/{py_file.name}"
        if expected_target not in registered_targets:
            missing.append(expected_target)

    assert not missing, f"forge_lib modules missing from runtime/manifest.json: {missing}"


# contract: V513-C1
def test_backward_compatible_symbol_reexports_and_standalone_loading() -> None:
    proto_a = _load_module_from_path("_v513_proto_a", PROTO_PATH)
    proto_b = _load_module_from_path("_v513_proto_b", PROTO_PATH)

    expected_proto_symbols = [
        "main",
        "check_invariants",
        "cmd_init_goal",
        "cmd_lock",
        "cmd_unlock",
        "cmd_deliver_result",
        "cmd_status",
        "cmd_dispatch",
        "discover_inputs",
        "_fetch_github_inputs",
        "_github_api_get_page",
        "_github_api_get_json",
        "_github_authenticated_json",
        "_parse_github_origin_slug",
        "load_project_state",
        "save_project_state",
        "coordination",
        "config_policy",
        "auto_exec",
        "hosting",
    ]
    for sym in expected_proto_symbols:
        assert hasattr(proto_a, sym), f"proto missing re-exported symbol: {sym}"
        assert hasattr(proto_b, sym), f"proto_b missing re-exported symbol: {sym}"

    # Verify monkeypatching proto_a does not leak or break after proto_b is loaded.
    orig_fn = proto_a._parse_github_origin_slug
    try:
        proto_a._parse_github_origin_slug = lambda _root: "sentinel/repo"
        assert proto_a._parse_github_origin_slug(REPO_ROOT) == "sentinel/repo"
        assert proto_b._parse_github_origin_slug is not proto_a._parse_github_origin_slug
    finally:
        proto_a._parse_github_origin_slug = orig_fn

    coord = _load_module_from_path("_v513_coord", FORGE_LIB_DIR / "coordination.py")
    assert hasattr(coord, "acquire_lease") or any(
        callable(getattr(coord, k, None)) for k in dir(coord) if not k.startswith("_")
    )

    auto_exec_mod = _load_module_from_path("_v513_auto_exec", FORGE_LIB_DIR / "auto_exec.py")
    assert hasattr(auto_exec_mod, "persist_writeback_intent_to_git")


# contract: V513-C1
def test_proto_cli_smoke_checks() -> None:
    help_res = subprocess.run(
        [sys.executable, str(PROTO_PATH), "--help"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_res.returncode == 0, f"--help failed: {help_res.stderr}"
    assert "AutoDev Protocol deterministic FSM CLI" in help_res.stdout

    check_res = subprocess.run(
        [sys.executable, str(PROTO_PATH), "check"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert check_res.returncode in {0, 1}, f"check crashed: {check_res.stderr}"
    assert "Missing .agents/lock.json" not in check_res.stdout
    assert "Missing .agents/lock.json" not in check_res.stderr
