"""Tests for W525-C1: Windows capability probe, forge-loop.py entrypoint, Python quoting, and custom harness shell boundary."""

from __future__ import annotations

import ast
import importlib.util
import pathlib
import subprocess
import sys
import threading
import types

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import config_policy, dispatch_ops, verify_signals  # noqa: E402


def _load_forge_loop_module() -> types.ModuleType:
    path = RUNTIME_SCRIPTS / "forge-loop.py"
    spec = importlib.util.spec_from_file_location("forge_loop_w525", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _init_minimal_agents_repo(tmp_path: pathlib.Path, *, include_py: bool, include_sh: bool) -> pathlib.Path:
    scripts_dir = tmp_path / ".agents" / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    (scripts_dir / "proto.py").write_text("# stub\n", encoding="utf-8")
    if include_py:
        (scripts_dir / "forge-loop.py").write_text("# stub\n", encoding="utf-8")
    if include_sh:
        (scripts_dir / "forge-loop.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / ".agents" / "config.json").write_text('{"schema_version": 1}\n', encoding="utf-8")
    return tmp_path


def _fake_git_runner(cmd: list[str], cwd: pathlib.Path, **kwargs):
    if cmd[:2] == ["git", "rev-parse"]:
        return subprocess.CompletedProcess(cmd, 0, stdout="true\n", stderr="")
    if cmd[:2] == ["git", "remote"]:
        return subprocess.CompletedProcess(cmd, 0, stdout="https://example.invalid/repo.git\n", stderr="")
    return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")


def test_w525_c1_config_policy_zero_os_environ_reads() -> None:
    # contract: W525-C1
    src = (REPO_ROOT / "runtime" / "scripts" / "forge_lib" / "config_policy.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    hits: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
            if node.attr in {"environ", "getenv"}:
                hits.append(node.lineno)
    assert not hits, f"config_policy.py must never read os.environ/os.getenv; found at lines {hits}"


def test_w525_c1_probe_capabilities_windows_prefers_forge_loop_py_without_sh(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # contract: W525-C1
    host = _init_minimal_agents_repo(tmp_path, include_py=True, include_sh=True)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\Python311\python.exe")

    rep = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: r"C:\Tools\bin\\" + name if name in {"git", "codex"} else None,
        check_remote=False,
        run_cmd_fn=_fake_git_runner,
        is_windows=True,
    )
    rr = rep["runtime_resolution"]
    fl_cap = rep["capabilities"]["forge_loop"]
    assert fl_cap["available"] is True
    assert fl_cap["py_available"] is True
    assert fl_cap["sh_available"] is True
    assert fl_cap["posix_shell_available"] is False
    assert fl_cap["path"] == ".agents/scripts/forge-loop.py"
    assert rr["control_plane"] == "external_loop"
    assert "forge-loop.sh" not in rr["driver_command"]
    assert rr["driver_command"] == (
        '"C:\\Program Files\\Python311\\python.exe" .agents/scripts/forge-loop.py --driver-managed --harness codex'
    )


def test_w525_c1_probe_capabilities_windows_sh_only_without_sh_honestly_degrades(
    tmp_path: pathlib.Path,
) -> None:
    # contract: W525-C1
    host = _init_minimal_agents_repo(tmp_path, include_py=False, include_sh=True)
    rep = config_policy.probe_capabilities(
        host,
        which_fn=lambda name: r"C:\Tools\bin\\" + name if name in {"git", "codex"} else None,
        check_remote=False,
        run_cmd_fn=_fake_git_runner,
        is_windows=True,
    )
    rr = rep["runtime_resolution"]
    fl_cap = rep["capabilities"]["forge_loop"]
    assert fl_cap["available"] is False
    assert fl_cap["py_available"] is False
    assert fl_cap["sh_available"] is True
    assert fl_cap["posix_shell_available"] is False
    assert rr["control_plane"] == "host_driver"
    assert "forge-loop.sh" not in rr["driver_command"]
    assert "posix_shell(sh|bash)" in rep["missing_capabilities"]
    assert any("no POSIX shell" in r for r in rr["degradation_reasons"])


def test_w525_c1_dispatch_ops_forge_loop_prefix_windows_and_posix(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # contract: W525-C1
    host = _init_minimal_agents_repo(tmp_path, include_py=True, include_sh=True)
    monkeypatch.setattr(verify_signals, "is_windows", lambda: True)
    assert dispatch_ops._forge_loop_cmd_prefix(host, '"C:\\Program Files\\Python311\\python.exe"') == (
        '"C:\\Program Files\\Python311\\python.exe" .agents/scripts/forge-loop.py'
    )

    monkeypatch.setattr(verify_signals, "is_windows", lambda: False)
    monkeypatch.setattr(dispatch_ops.shutil, "which", lambda name: None)
    assert dispatch_ops._forge_loop_cmd_prefix(host, "python3") == "python3 .agents/scripts/forge-loop.py"

    monkeypatch.setattr(dispatch_ops.shutil, "which", lambda name: "/bin/sh" if name == "sh" else None)
    assert dispatch_ops._forge_loop_cmd_prefix(host, "python3") == "sh .agents/scripts/forge-loop.sh"


def test_w525_c1_default_python_cmd_quotes_spaces_cross_platform() -> None:
    # contract: W525-C1
    assert verify_signals.default_python_cmd(
        env={"FORGE_PYTHON": r"C:\Program Files\Python311\python.exe"},
        is_windows_fn=lambda: True,
    ) == r'"C:\Program Files\Python311\python.exe"'
    assert verify_signals.default_python_cmd(
        env={"FORGE_PYTHON": r'"C:\Program Files\Python311\python.exe"'},
        is_windows_fn=lambda: True,
    ) == r'"C:\Program Files\Python311\python.exe"'
    assert verify_signals.default_python_cmd(
        env={"FORGE_PYTHON": "/tmp/dir with space/python3"},
        is_windows_fn=lambda: False,
    ) == "'/tmp/dir with space/python3'"
    assert verify_signals.default_python_cmd(
        env={"FORGE_PYTHON": "/opt/py/bin/python3.12"},
        is_windows_fn=lambda: False,
    ) == "/opt/py/bin/python3.12"


@pytest.mark.windows_smoke
def test_w525_c1_default_python_cmd_space_path_executes_exit_zero(tmp_path: pathlib.Path) -> None:
    # contract: W525-C1
    spaced_dir = tmp_path / "dir with space"
    spaced_dir.mkdir(parents=True, exist_ok=True)
    if verify_signals.is_windows():
        wrapper = spaced_dir / "py wrapper.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" %*\r\n', encoding="utf-8")
    else:
        wrapper = spaced_dir / "python wrapper"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)

    py_cmd = verify_signals.default_python_cmd(env={"FORGE_PYTHON": str(wrapper)})
    proc = verify_signals.run_shell_command(
        f'{py_cmd} -c "print(42)"',
        cwd=tmp_path,
        timeout=15.0,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr!r} stdout={proc.stdout!r}"
    assert proc.stdout.strip() == "42"


def test_w525_c1_forge_loop_custom_harness_windows_shell_boundary(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    # contract: W525-C1
    fl = _load_forge_loop_module()
    monkeypatch.setattr(verify_signals, "is_windows", lambda: True)

    custom_cmd = r'"C:\Program Files\Python311\python.exe" -c "print(\"hello world\")"'
    argv = fl._build_harness_argv("custom", custom_cmd, "ignored")
    assert isinstance(argv, str)
    assert argv == custom_cmd

    native_argv = fl._build_harness_argv("codex", "", "run slice")
    assert isinstance(native_argv, list)
    assert native_argv == ["codex", "exec", "run slice"]

    captured: dict[str, object] = {}

    class _DummyProc:
        returncode = 0
        stdout = None

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    def _fake_popen(popen_argv, **kwargs):
        captured["argv"] = popen_argv
        captured["kwargs"] = kwargs
        return _DummyProc()

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    rc, timed_out, _ = fl._run_harness_subprocess(
        argv,
        cwd=tmp_path,
        env={"PATH": ""},
        timeout_secs=5,
    )
    assert rc == 0
    assert timed_out is False
    assert captured["argv"] == custom_cmd
    kw = captured["kwargs"]
    assert isinstance(kw, dict)
    assert kw.get("shell") is True
    assert kw.get("creationflags") == getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    assert kw["env"]["PYTHONIOENCODING"] == "utf-8"


@pytest.mark.windows_smoke
def test_w525_c1_forge_loop_custom_harness_quotes_exit_code_and_timeout(tmp_path: pathlib.Path) -> None:
    # contract: W525-C1
    fl = _load_forge_loop_module()
    spaced_dir = tmp_path / "tool dir with space"
    spaced_dir.mkdir(parents=True, exist_ok=True)
    if verify_signals.is_windows():
        wrapper = spaced_dir / "py run.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" %*\r\n', encoding="utf-8")
        quoted_exe = f'"{wrapper}"'
        ok_cmd = f'{quoted_exe} -c "print(\\"nested ok\\")"'
        fail_cmd = f'{quoted_exe} -c "import sys; sys.exit(7)"'
        sleep_cmd = f'{quoted_exe} -c "import time; time.sleep(10)"'
    else:
        wrapper = spaced_dir / "py run"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)
        quoted_exe = f'"{wrapper}"'
        ok_cmd = f'{quoted_exe} -c "print(\'nested ok\')"'
        fail_cmd = f'{quoted_exe} -c "import sys; sys.exit(7)"'
        sleep_cmd = f'{quoted_exe} -c "import time; time.sleep(10)"'

    ok_argv = fl._build_harness_argv("custom", ok_cmd, "")
    rc_ok, to_ok, out_ok = fl._run_harness_subprocess(
        ok_argv,
        cwd=tmp_path,
        env=dict(**__import__("os").environ),
        timeout_secs=15,
        capture_stdout=True,
        merge_stderr=True,
    )
    assert rc_ok == 0 and not to_ok
    assert "nested ok" in out_ok

    fail_argv = fl._build_harness_argv("custom", fail_cmd, "")
    rc_fail, to_fail, _ = fl._run_harness_subprocess(
        fail_argv,
        cwd=tmp_path,
        env=dict(**__import__("os").environ),
        timeout_secs=15,
    )
    assert rc_fail == 7 and not to_fail

    sleep_argv = fl._build_harness_argv("custom", sleep_cmd, "")
    rc_to, timed_out, _ = fl._run_harness_subprocess(
        sleep_argv,
        cwd=tmp_path,
        env=dict(**__import__("os").environ),
        timeout_secs=1,
        active_procs=set(),
        procs_lock=threading.Lock(),
    )
    assert timed_out is True
    assert rc_to == 124
