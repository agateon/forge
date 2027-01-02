"""Pytest tier auto-classification and reusable isolated host template helpers."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_INTEGRATION_MODULES = {
    "test_forge_adoption.py",
    "test_v03_product_acceptance.py",
    "test_connector_turn.py",
}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Classify collected tests into `fast` vs `integration` tiers without altering execution."""
    for item in items:
        if item.get_closest_marker("fast") or item.get_closest_marker("integration"):
            continue
        file_name = Path(str(item.fspath)).name
        fixture_names = set(getattr(item, "fixturenames", ()))
        if file_name in _INTEGRATION_MODULES or "tmp_path" in fixture_names or "tmpdir" in fixture_names:
            item.add_marker(pytest.mark.integration)
        else:
            item.add_marker(pytest.mark.fast)


@pytest.fixture(autouse=True)
def _clear_ambient_forge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests hermetic when executed inside an active Forge driver/worker environment."""
    for key in list(os.environ):
        if key.startswith("FORGE_"):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture(scope="session")
def installed_host_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Session-cached clean host repository installed from current local runtime/."""
    base = tmp_path_factory.mktemp("forge_host_template") / "host"
    base.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(base)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(base), "config", "user.name", "Forge Test"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(base), "config", "user.email", "test@example.com"], check=True, capture_output=True)
    (base / "README.md").write_text("# Forge Host Template\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(base), "add", "README.md"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(base), "commit", "-m", "init"], check=True, capture_output=True)
    subprocess.run(
        ["sh", str(REPO_ROOT / "templates" / "install.sh"), str(base), "--source-dir", str(REPO_ROOT)],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(["git", "-C", str(base), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(base), "commit", "-m", "install forge"], check=True, capture_output=True)
    return base


@pytest.fixture
def clone_installed_host(
    installed_host_template: Path, tmp_path: Path
) -> Callable[[str], Path]:
    """Return a factory that clones the session-cached installed host into tmp_path via fast copytree."""
    def _clone(name: str = "host") -> Path:
        dst = tmp_path / name
        shutil.copytree(installed_host_template, dst)
        return dst

    return _clone
