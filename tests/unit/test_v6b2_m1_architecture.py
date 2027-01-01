# contract: V6B2-C1
"""Contract tests for Goal V6B2 / T101 (M1 six-layer architecture baseline)."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
PACKAGE_DIR = SRC_DIR / "agateon_forge"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"

for _p in (str(SRC_DIR),):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from agateon_forge import cli  # noqa: E402
from agateon_forge.cli import composition  # noqa: E402
from agateon_forge.runners import list_executors  # noqa: E402

LAYERS = ("domain", "store", "gitops", "runners", "engine", "cli")
LAYER_INDEX = {name: idx for idx, name in enumerate(LAYERS)}


def _module_name_for(path: Path) -> str:
    rel = path.relative_to(SRC_DIR).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_from_module(current_module: str, is_package: bool, level: int, module: str | None) -> str:
    if level == 0:
        return module or ""
    package_parts = current_module.split(".") if is_package else current_module.split(".")[:-1]
    keep = len(package_parts) - (level - 1)
    if keep < 1:
        return module or ""
    base = package_parts[:keep]
    if module:
        base.extend(module.split("."))
    return ".".join(base)


def _layer_of(module_name: str) -> str | None:
    if not module_name.startswith("agateon_forge."):
        return None
    parts = module_name.split(".")
    if len(parts) < 2:
        return None
    return parts[1] if parts[1] in LAYER_INDEX else None


def _layer_source_files() -> list[tuple[str, Path]]:
    files: list[tuple[str, Path]] = []
    for layer in LAYERS:
        layer_dir = PACKAGE_DIR / layer
        for py_file in sorted(layer_dir.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            files.append((layer, py_file))
    return files


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c1_six_layer_layout_and_no_reverse_upward_imports() -> None:
    # contract: V6B2-C1
    for layer in LAYERS:
        layer_dir = PACKAGE_DIR / layer
        assert (layer_dir / "__init__.py").is_file(), f"Missing layer package: {layer}"
        modules = [p for p in layer_dir.rglob("*.py") if "__pycache__" not in p.parts]
        assert len(modules) >= 1

    violations: list[str] = []
    for source_layer, py_file in _layer_source_files():
        source_idx = LAYER_INDEX[source_layer]
        module_name = _module_name_for(py_file)
        is_package = py_file.name == "__init__.py"
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                resolved = _resolve_from_module(module_name, is_package, node.level, node.module)
                targets.append(resolved)
                for alias in node.names:
                    if alias.name and alias.name != "*":
                        candidate = f"{resolved}.{alias.name}" if resolved else alias.name
                        if candidate.split(".")[-1].isidentifier():
                            targets.append(candidate)
            for target in targets:
                target_layer = _layer_of(target)
                if target_layer is None:
                    continue
                target_idx = LAYER_INDEX[target_layer]
                if target_idx > source_idx:
                    rel = py_file.relative_to(REPO_ROOT).as_posix()
                    violations.append(f"{rel}: {source_layer} imports upward {target_layer} ({target})")
                if source_layer == "domain" and target_idx > 0:
                    violations.append(f"{py_file}: domain must remain dependency-free ({target})")
    assert not violations, "Reverse/upward layer imports detected:\n" + "\n".join(violations)


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c1_thin_cli_and_composition_registry() -> None:
    # contract: V6B2-C1
    cli_shim = PACKAGE_DIR / "cli.py"
    assert cli_shim.is_file(), "Compatibility cli.py shim must remain packaged"
    assert len(cli_shim.read_text(encoding="utf-8").splitlines()) <= 120
    assert (PACKAGE_DIR / "cli" / "composition.py").is_file()

    composition.register_default_commands()
    command_names = {spec.name for spec in composition.list_commands()}
    expected = {
        "install",
        "vendor",
        "upgrade",
        "doctor",
        "skill",
        "protocol",
        "setup-host",
        "run",
        "status",
        "pause",
        "stop",
        "resume",
        "revise",
        "hygiene",
        "loop",
        "connector",
        "proto",
    }
    assert expected.issubset(command_names)

    executors = {spec.name for spec in list_executors()}
    assert {"proto", "proto-passthrough", "hygiene", "loop", "connector"}.issubset(executors)
    assert callable(getattr(cli, "main", None))
    assert hasattr(cli, "_ensure_agents_gitattributes")
    assert hasattr(cli, "FORGE_POINTER_BEGIN")


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c1_pyproject_packaging_zero_runtime_dependencies() -> None:
    # contract: V6B2-C1
    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    project = data["project"]
    assert project["dependencies"] == []
    assert project["requires-python"] == ">=3.11"
    assert project["scripts"]["forge"] == "agateon_forge.cli:main"
    setuptools_cfg = data["tool"]["setuptools"]
    packages = set(setuptools_cfg["packages"])
    for layer in LAYERS:
        assert f"agateon_forge.{layer}" in packages
    assert "agateon_forge.cli.commands" in packages
    assert "agateon_forge._runtime" in packages
    assert setuptools_cfg["package-dir"][""] == "src"
    assert setuptools_cfg["package-dir"]["agateon_forge._runtime"] == "runtime"
    assert data["tool"]["setuptools"]["dynamic"]["version"] == {"file": "VERSION"}


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Forge Test"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True, capture_output=True)


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c1_thin_and_vendored_cli_behavior_json_contract(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C1
    thin_repo = tmp_path / "thin_repo"
    thin_repo.mkdir()
    _init_git_repo(thin_repo)
    assert cli.main(["install", "--repo-root", str(thin_repo), "--json"]) == 0
    thin_receipt = json.loads(capsys.readouterr().out)
    assert thin_receipt["ok"] is True
    assert thin_receipt["install_mode"] == "thin"
    assert thin_receipt["installed_assets_count"] == 0
    assert not (thin_repo / ".agents" / "scripts").exists()
    assert (thin_repo / ".agents" / ".gitattributes").is_file()

    vendored_repo = tmp_path / "vendored_repo"
    vendored_repo.mkdir()
    _init_git_repo(vendored_repo)
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(vendored_repo), "--json"]) == 0
    vendored_receipt = json.loads(capsys.readouterr().out)
    assert vendored_receipt["ok"] is True
    assert vendored_receipt["install_mode"] == "vendored"
    assert vendored_receipt["installed_assets_count"] > 20
    assert (vendored_repo / ".agents" / "scripts" / "proto.py").is_file()

    assert cli.main(["doctor", "--repo-root", str(thin_repo), "--json"]) == 0
    doctor = json.loads(capsys.readouterr().out)
    assert doctor["ok"] is True
    assert doctor["install_mode"] == "thin"

    assert cli.main(["protocol", "--topic", "not-a-topic", "--json"]) == 2
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False
    assert "error" in err

    assert cli.main(["upgrade", "--to", "0.6.0-beta.2", "--repo-root", str(thin_repo), "--json"]) == 0
    upgrade = json.loads(capsys.readouterr().out)
    assert upgrade["ok"] is True
    assert upgrade["target_mode"] == "thin"
    assert upgrade["target_version"] == "0.6.0-beta.2"
    cfg = json.loads((thin_repo / ".agents" / "config.json").read_text(encoding="utf-8"))
    assert cfg["forge_version"] == "0.6.0-beta.2"
