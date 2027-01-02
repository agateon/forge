# contract: V6B2-C1
"""Contract tests for Goal V6B2 / T101 (M1 six-layer architecture baseline)."""

from __future__ import annotations

import ast
import importlib.util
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
DYNAMIC_IMPORT_CALLS = {
    "__import__",
    "builtins.__import__",
    "importlib.find_loader",
    "importlib.import_module",
    "importlib.util.find_loader",
    "importlib.util.find_spec",
    "importlib.util.spec_from_file_location",
    "importlib.util.spec_from_loader",
}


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


def _dotted_name(node: ast.AST, aliases: dict[str, str]) -> str:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        base = _dotted_name(node.value, aliases)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _callable_aliases(tree: ast.AST) -> dict[str, str]:
    aliases = {"builtins": "builtins", "importlib": "importlib"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    root = alias.name.split(".")[0]
                    aliases[root] = root
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                if alias.name == "*":
                    continue
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    for _ in range(3):
        changed = False
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            resolved = _dotted_name(node.value, aliases)
            if not resolved:
                continue
            for target in node.targets:
                if not isinstance(target, ast.Name):
                    continue
                if resolved in DYNAMIC_IMPORT_CALLS and aliases.get(target.id) != resolved:
                    aliases[target.id] = resolved
                    changed = True
        if not changed:
            break
    return aliases


def _static_string(node: ast.AST, constants: dict[str, str]) -> tuple[str | None, bool]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, True
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id], True
    if isinstance(node, ast.JoinedStr):
        chunks: list[str] = []
        complete = True
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                chunks.append(value.value)
            else:
                complete = False
                break
        return "".join(chunks), complete
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, left_complete = _static_string(node.left, constants)
        if left is None:
            return None, False
        if not left_complete:
            return left, False
        right, right_complete = _static_string(node.right, constants)
        if right is None:
            return left, False
        return left + right, right_complete
    return None, False


def _collect_string_constants(tree: ast.AST) -> dict[str, str]:
    constants: dict[str, str] = {}
    for _ in range(3):
        changed = False
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if not isinstance(target, ast.Name):
                continue
            value, complete = _static_string(node.value, constants)
            if complete and value is not None and constants.get(target.id) != value:
                constants[target.id] = value
                changed = True
        if not changed:
            break
    return constants


def _dynamic_import_targets(tree: ast.AST) -> list[tuple[int, str]]:
    aliases = _callable_aliases(tree)
    constants = _collect_string_constants(tree)
    targets: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = _dotted_name(node.func, aliases)
        if callee not in DYNAMIC_IMPORT_CALLS:
            continue
        target_node = node.args[0] if node.args else None
        if target_node is None:
            for keyword in node.keywords:
                if keyword.arg in {"name", "module"}:
                    target_node = keyword.value
                    break
        if target_node is None:
            continue
        target, _ = _static_string(target_node, constants)
        if target:
            targets.append((node.lineno, target))
    return targets


def _append_layer_violation(
    violations: list[str], *, rel: str, source_layer: str, target: str, dynamic: bool = False
) -> None:
    target_layer = _layer_of(target)
    if target_layer is None:
        if dynamic and target.startswith("agateon_forge."):
            violations.append(f"{rel}: {source_layer} has unresolved dynamic import ({target})")
        return
    source_idx = LAYER_INDEX[source_layer]
    target_idx = LAYER_INDEX[target_layer]
    verb = "dynamically imports" if dynamic else "imports"
    if target_idx > source_idx:
        violations.append(f"{rel}: {source_layer} {verb} upward {target_layer} ({target})")
    if source_layer == "domain" and target_idx > 0:
        violations.append(f"{rel}: domain must remain dependency-free ({verb} {target_layer}: {target})")


def _architecture_violations(rel: str, source_layer: str, source_text: str) -> list[str]:
    tree = ast.parse(source_text, filename=rel)
    module_name = rel.split("src/", 1)[-1].removesuffix(".py").replace("/", ".")
    is_package = module_name.endswith(".__init__")
    if is_package:
        module_name = module_name.removesuffix(".__init__")
    violations: list[str] = []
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
            _append_layer_violation(
                violations, rel=rel, source_layer=source_layer, target=target
            )
    for _lineno, target in _dynamic_import_targets(tree):
        _append_layer_violation(
            violations, rel=rel, source_layer=source_layer, target=target, dynamic=True
        )
    return violations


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
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        violations.extend(
            _architecture_violations(rel, source_layer, py_file.read_text(encoding="utf-8"))
        )
    assert not violations, "Reverse/upward layer imports detected:\n" + "\n".join(violations)


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c1_dynamic_import_detector_rejects_upward_layer_references() -> None:
    # contract: V6B2-C1
    gitops_dynamic = (
        "import importlib\n"
        "importlib.import_module('agateon_forge.engine.forge_lib.gitops_sync')\n"
    )
    runners_dynamic = (
        "from importlib import import_module as load\n"
        "load(f'agateon_forge.engine.forge_lib.{name}')\n"
    )
    engine_find_spec = (
        "from importlib.util import find_spec\n"
        "find_spec('agateon_forge.cli')\n"
    )
    aliased_dynamic = (
        "import importlib\n"
        "loader = importlib.import_module\n"
        "target = 'agateon_forge.cli'\n"
        "loader(target)\n"
    )
    same_layer = (
        "import importlib\n"
        "importlib.import_module(f'agateon_forge.engine.forge_lib.{name}')\n"
    )

    assert _architecture_violations(
        "src/agateon_forge/gitops/sync.py", "gitops", gitops_dynamic
    )
    assert _architecture_violations(
        "src/agateon_forge/runners/bridge.py", "runners", runners_dynamic
    )
    assert _architecture_violations(
        "src/agateon_forge/engine/goal_control.py", "engine", engine_find_spec
    )
    assert _architecture_violations(
        "src/agateon_forge/engine/forge_lib/user_control.py", "engine", aliased_dynamic
    )
    assert _architecture_violations(
        "src/agateon_forge/engine/gates/_runtime_bridge.py", "engine", same_layer
    ) == []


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


def _load_sync_controller_module():
    path = REPO_ROOT / "scripts" / "sync_controller.py"
    spec = importlib.util.spec_from_file_location("forge_sync_controller_t106", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_t106_forge_lib_package_is_sole_source_authority() -> None:
    # contract: V6B2-C1
    src_forge_lib = PACKAGE_DIR / "engine" / "forge_lib"
    runtime_forge_lib = REPO_ROOT / "runtime" / "scripts" / "forge_lib"
    agents_forge_lib = REPO_ROOT / ".agents" / "scripts" / "forge_lib"
    assert src_forge_lib.is_dir() and runtime_forge_lib.is_dir() and agents_forge_lib.is_dir()

    src_names = sorted(p.name for p in src_forge_lib.glob("*.py") if p.is_file())
    runtime_names = sorted(p.name for p in runtime_forge_lib.glob("*.py") if p.is_file())
    agents_names = sorted(p.name for p in agents_forge_lib.glob("*.py") if p.is_file())
    assert len(src_names) == 40
    assert src_names == runtime_names == agents_names
    for name in src_names:
        src_bytes = (src_forge_lib / name).read_bytes()
        assert (runtime_forge_lib / name).read_bytes() == src_bytes, name
        assert (agents_forge_lib / name).read_bytes() == src_bytes, name

    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    assert "agateon_forge.engine.forge_lib" in set(data["tool"]["setuptools"]["packages"])

    runtime_bridge_src = (PACKAGE_DIR / "engine" / "gates" / "_runtime_bridge.py").read_text(
        encoding="utf-8"
    )
    assert "agateon_forge.engine.forge_lib" in runtime_bridge_src
    assert 'f"forge_lib.' not in runtime_bridge_src
    bridge_src = (PACKAGE_DIR / "runners" / "bridge.py").read_text(encoding="utf-8")
    sync_src = (PACKAGE_DIR / "gitops" / "sync.py").read_text(encoding="utf-8")
    assert "get_scripts_dir()" in bridge_src
    assert "get_scripts_dir()" in sync_src
    assert 'import_module("forge_lib.user_control")' in bridge_src
    assert 'import_module("forge_lib.gitops_sync")' in sync_src

    from agateon_forge.engine.gates._runtime_bridge import load_forge_lib
    from agateon_forge.gitops import sync as gitops_sync_facade
    from agateon_forge.runners.bridge import (
        load_schema_compat,
        load_user_control_module,
        render_initial_config_json,
    )
    from agateon_forge.store.runtime_bundle import get_scripts_dir

    assert load_forge_lib("gates_ops").__name__ == "agateon_forge.engine.forge_lib.gates_ops"
    assert load_forge_lib("verify_binding").__name__ == "agateon_forge.engine.forge_lib.verify_binding"
    expected_runtime_lib = (get_scripts_dir() / "forge_lib").resolve()
    schema_mod = load_schema_compat()
    user_mod = load_user_control_module()
    assert Path(schema_mod.__file__).resolve() == expected_runtime_lib / "schema_compat.py"
    assert Path(user_mod.__file__).resolve() == expected_runtime_lib / "user_control.py"
    assert gitops_sync_facade.GitSyncError.__module__ == "forge_lib.gitops_sync"
    sync_mod = sys.modules[gitops_sync_facade.GitSyncError.__module__]
    assert Path(sync_mod.__file__).resolve() == expected_runtime_lib / "gitops_sync.py"
    rendered = render_initial_config_json("Demo", install_mode="thin", forge_version="0.6.0-beta.2")
    assert isinstance(rendered, str) and json.loads(rendered)["forge_version"] == "0.6.0-beta.2"

    controller = _load_sync_controller_module()
    assert controller.check_source_parity(REPO_ROOT) == []
    source_sync = controller.sync_source_to_runtime(REPO_ROOT)
    assert source_sync["ok"] is True and source_sync["errors"] == []
    assert source_sync["source_count"] == 40


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_t106_sync_controller_generates_runtime_and_agents_from_source(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C1
    controller = _load_sync_controller_module()
    repo = tmp_path / "source_sync_repo"
    src_dir = repo / "src" / "agateon_forge" / "engine" / "forge_lib"
    src_dir.mkdir(parents=True)
    for name in ("__init__.py", "alpha.py", "beta.py"):
        (src_dir / name).write_text(f"# {name}\nVALUE = {len(name)}\n", encoding="utf-8")
    runtime_dir = repo / "runtime" / "scripts" / "forge_lib"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "stale.py").write_text("stale\n", encoding="utf-8")

    result = controller.sync_source_to_runtime(repo)
    assert result["ok"] is True and result["code"] == "SOURCE_SYNCED"
    assert result["source_count"] == 3 and result["runtime_count"] == 3 and result["agents_count"] == 3
    agents_dir = repo / ".agents" / "scripts" / "forge_lib"
    expected = {"__init__.py", "alpha.py", "beta.py"}
    for target in (runtime_dir, agents_dir):
        assert {p.name for p in target.glob("*.py")} == expected
        for name in expected:
            assert (target / name).read_bytes() == (src_dir / name).read_bytes()
    assert not (runtime_dir / "stale.py").exists()
    assert controller.check_source_parity(repo) == []

    again = controller.sync_source_to_runtime(repo)
    assert again["ok"] is True and again["changed"] == [] and again["removed"] == []

    (runtime_dir / "alpha.py").write_text("drifted runtime\n", encoding="utf-8")
    errors = controller.check_source_parity(repo)
    assert any("SOURCE_RUNTIME_CONTENT_MISMATCH" in err for err in errors), errors
    (agents_dir / "beta.py").write_text("drifted agents\n", encoding="utf-8")
    errors = controller.check_source_parity(repo)
    assert any("SOURCE_AGENTS_CONTENT_MISMATCH" in err for err in errors), errors

    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "sync_controller.py"),
            "--repo-root",
            str(repo),
            "--sync-source",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True and payload["code"] == "SOURCE_SYNCED"
    assert (runtime_dir / "alpha.py").read_bytes() == (src_dir / "alpha.py").read_bytes()
    assert (agents_dir / "beta.py").read_bytes() == (src_dir / "beta.py").read_bytes()
    assert controller.check_source_parity(repo) == []

    # End-to-end controller sync: default sync generates runtime from source, and
    # --check rejects live runtime drift even when the pinned archive still matches.
    ctrl_repo = tmp_path / "controller_repo"
    ctrl_repo.mkdir()
    _init_git_repo(ctrl_repo)
    ctrl_src = ctrl_repo / "src" / "agateon_forge" / "engine" / "forge_lib"
    ctrl_src.mkdir(parents=True)
    (ctrl_src / "alpha.py").write_text("VALUE = 1\n", encoding="utf-8")
    ctrl_runtime = ctrl_repo / "runtime" / "scripts" / "forge_lib"
    ctrl_runtime.mkdir(parents=True)
    (ctrl_runtime / "alpha.py").write_text("VALUE = 1\n", encoding="utf-8")
    (ctrl_repo / "VERSION").write_text("0.6.0-beta.2\n", encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "runtime_assets": [
            {
                "src": "runtime/scripts/forge_lib/alpha.py",
                "dst": ".agents/scripts/forge_lib/alpha.py",
                "overwrite": True,
                "executable": False,
            }
        ],
    }
    (ctrl_repo / "runtime" / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    ci_dir = ctrl_repo / ".github" / "workflows"
    ci_dir.mkdir(parents=True)
    ci_path = ci_dir / "ci.yml"
    ci_path.write_text(f'env:\n  TRUSTED_CONTROLLER_SHA: "{"0" * 40}"\n', encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=ctrl_repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "controller v1"], cwd=ctrl_repo, check=True, capture_output=True
    )
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ctrl_repo, check=True, capture_output=True, text=True
    ).stdout.strip()

    synced = controller.run_sync(ctrl_repo, from_ref=head)
    assert synced["ok"] is True and synced["code"] == "SYNCED"
    assert (ctrl_repo / ".agents" / "scripts" / "forge_lib" / "alpha.py").read_bytes() == (
        ctrl_src / "alpha.py"
    ).read_bytes()
    assert controller.run_sync(ctrl_repo, check_only=True)["ok"] is True

    (ctrl_runtime / "alpha.py").write_text("VALUE = 2\n", encoding="utf-8")
    drifted = controller.run_sync(ctrl_repo, check_only=True)
    assert drifted["ok"] is False and drifted["code"] == "PARITY_FAILED"
    assert any("SOURCE_RUNTIME_CONTENT_MISMATCH" in err for err in drifted["errors"])
