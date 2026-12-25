"""Unit tests for V513-C6: experimental session_continuation gating, zero-network guard demo, and docs honesty."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import config_policy  # noqa: E402


def _load_forge_loop_module():
    path = RUNTIME_SCRIPTS / "forge-loop.py"
    spec = importlib.util.spec_from_file_location("forge_loop_v0513_t205", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# contract: V513-C6
def test_v0513_c6_session_continuation_experimental_and_disabled_by_default(tmp_path: Path) -> None:
    assert config_policy.is_session_continuation_enabled(tmp_path) is False

    caps = config_policy.probe_capabilities(
        tmp_path,
        which_fn=lambda name: f"/fake/bin/{name}" if name in ("git", "codex", "claude", "opencode") else None,
        check_remote=False,
    )
    sc = caps["capabilities"]["cli_harnesses"]["session_continuation"]
    for harness in ("codex", "claude", "opencode", "dsh"):
        entry = sc[harness]
        assert entry["experimental"] is True, f"{harness} must be marked experimental"
        assert entry["enabled"] is False, f"{harness} must be disabled by default"
        assert entry["live_binary_verified"] is False
    assert sc["dsh"]["native_cli_resume"] is False

    # Explicit opt-in via .agents/config.json flips enabled to True while remaining experimental
    cfg_dir = tmp_path / ".agents"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(
        json.dumps({"session_continuation": {"enabled": True}}) + "\n",
        encoding="utf-8",
    )
    assert config_policy.is_session_continuation_enabled(tmp_path) is True
    caps_opt_in = config_policy.probe_capabilities(
        tmp_path,
        which_fn=lambda name: f"/fake/bin/{name}" if name in ("git", "codex") else None,
        check_remote=False,
    )
    sc_opt_in = caps_opt_in["capabilities"]["cli_harnesses"]["session_continuation"]
    assert sc_opt_in["codex"]["experimental"] is True
    assert sc_opt_in["codex"]["enabled"] is True


# contract: V513-C6
def test_v0513_c6_forge_loop_flag_gates_experimental_session_continuation() -> None:
    fl = _load_forge_loop_module()
    default_args = fl.parse_args([])
    assert default_args.enable_experimental_session_continuation is False

    opted_args = fl.parse_args(["--enable-experimental-session-continuation"])
    assert opted_args.enable_experimental_session_continuation is True


# contract: V513-C6
def test_v0513_c6_guard_demo_zero_network_runnable() -> None:
    demo_script = REPO_ROOT / "examples" / "guard-demo" / "run_demo.py"
    demo_readme = REPO_ROOT / "examples" / "guard-demo" / "README.md"
    assert demo_script.is_file()
    assert demo_readme.is_file()

    proc = subprocess.run(
        [sys.executable, str(demo_script), "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"guard-demo failed: {proc.stderr or proc.stdout}"
    data = json.loads(proc.stdout)
    assert data["all_assertions_passed"] is True
    assert data["init"]["stateless_ok"] is True
    assert data["init"]["branch_unchanged"] is True
    assert data["verify"]["exit_code"] == 0
    assert data["counterexample_self_review"]["rejected"] is True
    assert data["happy_path_independent_review"]["passed"] is True
    assert data["counterexample_stale_receipt"]["rejected"] is True


# contract: V513-C6
def test_v0513_c6_docs_single_source_of_truth_and_honesty() -> None:
    version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    readme_en = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    readme_zh = (REPO_ROOT / "README.zh-CN.md").read_text(encoding="utf-8")
    adoption = (REPO_ROOT / "docs" / "ADOPTION-GUIDE.md").read_text(encoding="utf-8")
    research = (REPO_ROOT / "docs" / "research" / "README.md").read_text(encoding="utf-8")

    # Active v{VERSION} install links preserved until T999
    assert f"v{version}" in readme_en
    assert f"v{version}" in readme_zh
    assert f"v{version}" in adoption

    # Stale hardcoded asset count removed from ADOPTION-GUIDE.md
    assert "21 runtime assets" not in adoption
    assert "runtime/manifest.json" in adoption

    # Guard demo linked from both READMEs
    assert "examples/guard-demo/run_demo.py" in readme_en
    assert "examples/guard-demo/run_demo.py" in readme_zh

    # Honest experimental/default-off disclosure across docs
    for text, label in (
        (readme_en, "README.md"),
        (readme_zh, "README.zh-CN.md"),
        (adoption, "docs/ADOPTION-GUIDE.md"),
        (research, "docs/research/README.md"),
    ):
        assert "experimental: true" in text, f"{label} missing experimental: true disclosure"
        assert "session_continuation" in text, f"{label} missing session_continuation disclosure"
