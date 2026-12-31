# contract: V518-C1
"""Unit tests for Goal V518 native Windows support — V518-C1 (LF & UTF-8 hygiene)."""

from __future__ import annotations

import ast
import importlib.util
import pathlib
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
FORGE_LIB = RUNTIME_SCRIPTS / "forge_lib"

if str(RUNTIME_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RUNTIME_SCRIPTS))

from forge_lib import auto_exec, coordination_digest, guard_ops  # noqa: E402

REQUIRED_LF_PATTERNS = (
    "*.sh",
    "*.py",
    "*.yaml",
    "*.yml",
    "*.jsonl",
    ".gitattributes",
    ".gitignore",
)

SUBPROCESS_TEXT_FUNCS = {
    "subprocess.run",
    "subprocess.Popen",
    "subprocess.check_output",
    "subprocess.check_call",
    "subprocess.call",
}


def _git(cwd: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout


def test_v0518_c1_gitattributes_enforce_lf() -> None:
    """Both .gitattributes and templates/.gitattributes enforce eol=lf on required patterns."""
    for rel in (".gitattributes", "templates/.gitattributes"):
        path = REPO_ROOT / rel
        assert path.is_file(), f"missing {rel}"
        content = path.read_text(encoding="utf-8")
        assert "contract: V518-C1" in content
        assert "eol=lf" in content
        lines = [line.strip() for line in content.splitlines() if line.strip() and not line.strip().startswith("#")]
        for pattern in REQUIRED_LF_PATTERNS:
            matched = [line for line in lines if line.startswith(pattern + " ") and "eol=lf" in line]
            assert matched, f"{rel} missing eol=lf rule for {pattern}"


def test_v0518_c1_normalize_lf_helpers() -> None:
    """LF normalization converts CRLF/CR to LF while preserving binary payloads."""
    assert coordination_digest.normalize_lf_bytes(b"a\r\nb\rc\n") == b"a\nb\nc\n"
    assert coordination_digest.normalize_lf_text("a\r\nb\rc\n") == "a\nb\nc\n"
    # Binary payloads with NUL bytes or binary extensions must not be altered.
    raw_bin = b"\x89PNG\r\n\x1a\n\x00\r\n"
    assert coordination_digest.normalize_lf_bytes(raw_bin, path="img.png") == raw_bin
    assert coordination_digest.normalize_lf_bytes(b"abc\r\n\x00def", path="data.txt") == b"abc\r\n\x00def"
    assert coordination_digest.normalize_lf_bytes(b"abc\r\ndef", path="archive.zip") == b"abc\r\ndef"


def test_v0518_c1_product_tree_digest_crlf_lf_invariant(tmp_path: pathlib.Path) -> None:
    """compute_product_tree_digest produces identical hashes for LF commit and CRLF worktree."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test User")
    _git(tmp_path, "config", "core.autocrlf", "false")

    sample = tmp_path / "app.py"
    sample.write_bytes(b"print('hello')\nprint('world')\n")
    _git(tmp_path, "add", "app.py")
    _git(tmp_path, "commit", "-m", "initial")

    ref_digest = auto_exec.compute_product_tree_digest(tmp_path, ref="HEAD")
    lf_wt_digest = auto_exec.compute_product_tree_digest(tmp_path)
    assert ref_digest == lf_wt_digest

    # Rewrite the working-tree copy with CRLF endings (simulating Windows autocrlf checkout).
    sample.write_bytes(b"print('hello')\r\nprint('world')\r\n")
    crlf_wt_digest = auto_exec.compute_product_tree_digest(tmp_path)
    assert crlf_wt_digest == lf_wt_digest
    assert crlf_wt_digest == ref_digest


def test_v0518_c1_verification_input_digest_and_guard_digest_crlf_invariant(tmp_path: pathlib.Path) -> None:
    """coordination_digest and guard_ops produce identical digests across CRLF/LF worktrees."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test User")
    _git(tmp_path, "config", "core.autocrlf", "false")

    goal_dir = tmp_path / ".agents" / "goals" / "G1"
    goal_dir.mkdir(parents=True)
    (goal_dir / "GOAL.md").write_bytes(b"# Goal G1\n\nLine 2\n")
    (goal_dir / "ACCEPTANCE.json").write_bytes(b'{"schema_version": 1}\n')
    coord = tmp_path / ".agents" / "coordination.json"
    coord.write_bytes(b'{"schema_version": 2, "active_goals": {"G1": {"status": "ACTIVE"}}}\n')
    src = tmp_path / "src.py"
    src.write_bytes(b"x = 1\ny = 2\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")

    lf_vid = coordination_digest.compute_repo_verification_input_digest(tmp_path, goal_id="G1")
    # For guard_ops.compute_tree_digest in a Git repo, use an untracked file so git status stays '??'
    untracked = tmp_path / "notes.txt"
    untracked.write_bytes(b"line 1\nline 2\n")
    lf_guard = guard_ops.compute_tree_digest(tmp_path)
    untracked.write_bytes(b"line 1\r\nline 2\r\n")
    crlf_guard = guard_ops.compute_tree_digest(tmp_path)
    assert crlf_guard == lf_guard

    # Rewrite tracked text files with CRLF endings for verification_input_digest.
    (goal_dir / "GOAL.md").write_bytes(b"# Goal G1\r\n\r\nLine 2\r\n")
    (goal_dir / "ACCEPTANCE.json").write_bytes(b'{"schema_version": 1}\r\n')
    src.write_bytes(b"x = 1\r\ny = 2\r\n")
    crlf_vid = coordination_digest.compute_repo_verification_input_digest(tmp_path, goal_id="G1")
    assert crlf_vid["verification_input_digest"] == lf_vid["verification_input_digest"]

    # Non-Git fallback path in guard_ops.compute_tree_digest.
    nongit = tmp_path / "nongit"
    nongit.mkdir()
    (nongit / "a.py").write_bytes(b"a = 1\nb = 2\n")
    ng_lf = guard_ops.compute_tree_digest(nongit)
    (nongit / "a.py").write_bytes(b"a = 1\r\nb = 2\r\n")
    ng_crlf = guard_ops.compute_tree_digest(nongit)
    assert ng_crlf == ng_lf
    assert guard_ops._sha256_text("a\r\nb\n") == guard_ops._sha256_text("a\nb\n")


def test_v0518_c1_all_text_subprocess_calls_specify_utf8_encoding() -> None:
    """Every text-mode subprocess call in runtime/scripts/ and src/agateon_forge/ sets encoding='utf-8'."""
    violations: list[str] = []
    for root_name in ("runtime/scripts", "src/agateon_forge"):
        root = REPO_ROOT / root_name
        if not root.exists():
            continue
        for py_file in sorted(root.rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if not (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "subprocess"
                ):
                    continue
                fname = f"subprocess.{node.func.attr}"
                if fname not in SUBPROCESS_TEXT_FUNCS:
                    continue
                kw = {k.arg: k.value for k in node.keywords if k.arg is not None}
                if "text" not in kw and "universal_newlines" not in kw:
                    continue
                if "encoding" not in kw:
                    violations.append(f"{py_file.relative_to(REPO_ROOT)}:{node.lineno} {fname} missing encoding=")
                else:
                    enc_src = ast.unparse(kw["encoding"])
                    if "utf-8" not in enc_src.lower():
                        violations.append(
                            f"{py_file.relative_to(REPO_ROOT)}:{node.lineno} {fname} non-utf8 encoding={enc_src}"
                        )
    assert not violations, "Text-mode subprocess calls missing encoding='utf-8':\n" + "\n".join(violations)


def test_v0518_c1_structural_invariants() -> None:
    """Preserve config_policy no-os.environ and auto_exec <= 2000 line invariants."""
    cp_path = FORGE_LIB / "config_policy.py"
    cp_tree = ast.parse(cp_path.read_text(encoding="utf-8"), filename=str(cp_path))
    env_hits = [
        node.lineno
        for node in ast.walk(cp_tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "os"
        and node.attr == "environ"
    ]
    assert not env_hits, f"config_policy.py reads os.environ at lines {env_hits}"

    ae_path = FORGE_LIB / "auto_exec.py"
    ae_lines = len(ae_path.read_text(encoding="utf-8").splitlines())
    assert ae_lines <= 2000, f"auto_exec.py exceeded 2000 lines: {ae_lines}"


# contract: V518-C2
def test_v0518_c2_no_hardcoded_sh_c_in_runtime_runners() -> None:
    """fsm_ops.py, verify_signals.py, and forge-loop.py must not hardcode ['sh', '-c', ...]."""
    targets = (
        FORGE_LIB / "fsm_ops.py",
        FORGE_LIB / "verify_signals.py",
        RUNTIME_SCRIPTS / "forge-loop.py",
    )
    hits: list[str] = []
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.List) or len(node.elts) < 2:
                continue
            first, second = node.elts[0], node.elts[1]
            if (
                isinstance(first, ast.Constant)
                and first.value == "sh"
                and isinstance(second, ast.Constant)
                and second.value == "-c"
            ):
                hits.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}")
    assert not hits, f"Found hardcoded ['sh', '-c', ...] literals: {hits}"


def test_v0518_c2_build_shell_argv_cross_platform() -> None:
    """build_shell_argv selects COMSPEC/cmd.exe on Windows and sh on POSIX."""
    from forge_lib import verify_signals

    win_argv = verify_signals.build_shell_argv(
        "echo hi",
        is_windows_fn=lambda: True,
        env={},
    )
    assert win_argv == ["cmd.exe", "/d", "/c", "echo hi"]

    custom_win = verify_signals.build_shell_argv(
        "echo hi",
        is_windows_fn=lambda: True,
        env={"COMSPEC": r"C:\Windows\System32\cmd.exe"},
    )
    assert custom_win == [r"C:\Windows\System32\cmd.exe", "/d", "/c", "echo hi"]

    posix_argv = verify_signals.build_shell_argv(
        "echo hi",
        is_windows_fn=lambda: False,
        which_fn=lambda name: "/usr/bin/sh" if name == "sh" else None,
    )
    assert posix_argv == ["/usr/bin/sh", "-c", "echo hi"]


def test_v0518_c2_run_shell_command_exit_code_utf8_and_timeout(tmp_path: pathlib.Path) -> None:
    """run_shell_command preserves exit codes, UTF-8 output, and cleans up timed-out commands."""
    import pytest
    from forge_lib import verify_signals

    ok = verify_signals.run_shell_command(
        f'"{sys.executable}" -c "print(\'héllo-✓\')"',
        cwd=tmp_path,
        timeout=10,
    )
    assert ok.returncode == 0
    assert "héllo-✓" in ok.stdout

    fail = verify_signals.run_shell_command(
        f'"{sys.executable}" -c "import sys; sys.exit(7)"',
        cwd=tmp_path,
        timeout=10,
    )
    assert fail.returncode == 7

    with pytest.raises(subprocess.TimeoutExpired):
        verify_signals.run_shell_command(
            f'"{sys.executable}" -c "import time; time.sleep(10)"',
            cwd=tmp_path,
            timeout=0.3,
            grace_secs=0.2,
        )


def test_v0518_c2_run_shell_command_windows_uses_shell_true_and_utf8_env(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On Windows, run_shell_command passes raw cmd with shell=True and defaults PYTHONIOENCODING=utf-8."""
    from forge_lib import verify_signals

    captured: dict[str, object] = {}

    class _FakeProc:
        returncode = 0

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            return ("win-smoke-✓\n", "")

    def _fake_popen(args: object, **kwargs: object) -> _FakeProc:
        captured["args"] = args
        captured["kwargs"] = kwargs
        return _FakeProc()

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)

    cmd = f'"{sys.executable}" -c "print(\'win-smoke-✓\')"'
    caller_env = {"CUSTOM_FLAG": "1"}
    res = verify_signals.run_shell_command(
        cmd,
        cwd=tmp_path,
        env=caller_env,
        timeout=10,
        is_windows_fn=lambda: True,
    )
    assert res.returncode == 0
    assert res.args == cmd
    assert isinstance(captured["args"], str)
    assert captured["args"] == cmd
    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs.get("shell") is True
    assert kwargs.get("creationflags") == getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    child_env = kwargs.get("env")
    assert isinstance(child_env, dict)
    assert child_env.get("PYTHONIOENCODING") == "utf-8"
    assert child_env.get("CUSTOM_FLAG") == "1"
    assert "PYTHONIOENCODING" not in caller_env

    # Explicit PYTHONIOENCODING in caller env must be preserved.
    explicit_env = {"PYTHONIOENCODING": "latin-1"}
    verify_signals.run_shell_command(
        cmd,
        cwd=tmp_path,
        env=explicit_env,
        timeout=10,
        is_windows_fn=lambda: True,
    )
    kwargs2 = captured["kwargs"]
    assert isinstance(kwargs2, dict)
    child_env2 = kwargs2.get("env")
    assert isinstance(child_env2, dict)
    assert child_env2.get("PYTHONIOENCODING") == "latin-1"


def test_v0518_c2_terminate_process_tree_windows_taskkill() -> None:
    """On Windows, terminate_process_tree invokes taskkill /T /F /PID."""
    from forge_lib import verify_signals

    calls: list[list[str]] = []

    class _FakeProc:
        pid = 43210

        def poll(self) -> int | None:
            return None

        def kill(self) -> None:
            raise AssertionError("proc.kill should not be used when taskkill succeeds")

        def wait(self, timeout: float | None = None) -> int:
            return 0

    def _fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        assert kwargs.get("encoding") == "utf-8"
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    verify_signals.terminate_process_tree(
        _FakeProc(),  # type: ignore[arg-type]
        is_windows_fn=lambda: True,
        run_fn=_fake_run,
    )
    assert calls == [["taskkill", "/T", "/F", "/PID", "43210"]]


def test_v0518_c2_python_resolver_skips_windows_store_stubs() -> None:
    """resolve_python_executable and default_python_cmd skip WindowsApps stubs and honor FORGE_PYTHON."""
    from forge_lib import verify_signals

    assert verify_signals.is_windows_store_python_stub(
        r"C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python3.exe"
    )
    assert verify_signals.is_windows_store_python_stub(
        "C:/Users/alice/AppData/Local/Microsoft/WindowsApps/python3.11.exe"
    )
    assert not verify_signals.is_windows_store_python_stub(r"C:\Python311\python.exe")
    assert not verify_signals.is_windows_store_python_stub("/usr/bin/python3")

    # FORGE_PYTHON always wins on both Windows and POSIX.
    assert verify_signals.resolve_python_executable(
        env={"FORGE_PYTHON": r"C:\custom\python.exe"},
        is_windows_fn=lambda: True,
    ) == r"C:\custom\python.exe"
    assert verify_signals.default_python_cmd(
        env={"FORGE_PYTHON": "/opt/py/bin/python3.12"},
        is_windows_fn=lambda: False,
    ) == "/opt/py/bin/python3.12"

    # Skip WindowsApps stub in sys.executable and resolve real python from PATH.
    resolved = verify_signals.resolve_python_executable(
        env={},
        is_windows_fn=lambda: True,
        executable_override=r"C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python3.exe",
        which_fn=lambda name: r"C:\Python311\python.exe" if name == "python" else None,
    )
    assert resolved == r"C:\Python311\python.exe"

    # POSIX default_python_cmd preserves 'python3' when FORGE_PYTHON is unset.
    assert verify_signals.default_python_cmd(env={}, is_windows_fn=lambda: False) == "python3"


def test_v0518_c2_pid_liveness_and_symlink_copy_fallback(tmp_path: pathlib.Path) -> None:
    """PID liveness check, symlink-to-copy fallback, and POSIX path normalization work cross-platform."""
    import os
    from forge_lib import check_ops, verify_signals

    assert verify_signals.is_pid_running(os.getpid()) is True
    assert verify_signals.is_pid_running(0) is False
    assert verify_signals.is_pid_running(-5) is False
    assert verify_signals.is_pid_running(999_999_999) is False

    # check_ops._is_local_loop_running reads repo-local .tmp/forge-loop.pid
    assert check_ops._is_local_loop_running(tmp_path) is False
    pid_file = tmp_path / ".tmp" / "forge-loop.pid"
    pid_file.parent.mkdir(parents=True)
    pid_file.write_text(f"{os.getpid()}\n", encoding="utf-8")
    assert check_ops._is_local_loop_running(tmp_path) is True
    pid_file.write_text("999999999\n", encoding="utf-8")
    assert check_ops._is_local_loop_running(tmp_path) is False

    # Simulate Windows without Developer Mode (OSError WinError 1314) for file and directory copy fallback.
    src_file = tmp_path / "src.txt"
    src_file.write_text("hello windows", encoding="utf-8")
    dst_file = tmp_path / "nested" / "dst.txt"

    def _deny_symlink(src: pathlib.Path, dst: pathlib.Path) -> None:
        raise OSError(1314, "A required privilege is not held by the client")

    mode_file = verify_signals.link_or_copy(src_file, dst_file, symlink_fn=_deny_symlink)
    assert mode_file == "copy"
    assert not dst_file.is_symlink()
    assert dst_file.read_text(encoding="utf-8") == "hello windows"

    src_dir = tmp_path / "src_dir"
    src_dir.mkdir()
    (src_dir / "item.txt").write_text("payload", encoding="utf-8")
    dst_dir = tmp_path / "dst_dir"
    mode_dir = verify_signals.link_or_copy(src_dir, dst_dir, symlink_fn=_deny_symlink)
    assert mode_dir == "copy"
    assert not dst_dir.is_symlink()
    assert (dst_dir / "item.txt").read_text(encoding="utf-8") == "payload"

    # Relative path normalization handles Windows backslashes and leading './'.
    assert verify_signals.normalize_rel_path(r".\src\app\main.py") == "src/app/main.py"
    assert verify_signals.normalize_rel_path("./a\\b\\c.txt") == "a/b/c.txt"


# contract: V518-C3
def test_v0518_c3_real_repo_has_zero_platform_assumptions() -> None:
    """hygiene_check.scan_platform_assumptions finds zero R1-R6 issues on the Forge repo."""
    import hygiene_check

    findings = hygiene_check.scan_platform_assumptions(REPO_ROOT)
    assert findings == [], "Unexpected platform-assumption findings:\n" + "\n".join(
        hygiene_check.format_platform_finding(f) for f in findings
    )


def test_v0518_c3_scanner_catches_r1_through_r6_violations(tmp_path: pathlib.Path) -> None:
    """Each rule R1-R6 catches synthetic platform-assumption regressions."""
    import hygiene_check

    # R1 (Python + shell)
    py_r1 = tmp_path / "r1.py"
    py_r1.write_text('TOOL = "/usr/bin/env"\nALT = "/bin/awk"\n', encoding="utf-8")
    sh_r1 = tmp_path / "r1.sh"
    sh_r1.write_text("#!/usr/bin/env bash\n/bin/ls /etc\n", encoding="utf-8")

    # R2 (bare python3 in subprocess argv & command string)
    py_r2 = tmp_path / "r2.py"
    py_r2.write_text(
        'import subprocess\nsubprocess.run(["python3", "-V"])\nsubprocess.check_output("python3 -V", shell=True)\n',
        encoding="utf-8",
    )

    # R3 (POSIX-only -L symlink assertion in shell & Python string)
    sh_r3 = tmp_path / "r3.sh"
    sh_r3.write_text('#!/bin/sh\nif [ -L "$TARGET" ]; then echo link; fi\n', encoding="utf-8")
    py_r3 = tmp_path / "r3.py"
    py_r3.write_text('CHECK = \'[ -L "$TARGET" ]\'\n', encoding="utf-8")

    # R4 (hardcoded /tmp path in Python runtime code)
    py_r4 = tmp_path / "r4.py"
    py_r4.write_text('LOG_PATH = "/tmp/forge-debug.log"\n', encoding="utf-8")

    # R5 (bare Unix-only tools bc, seq, timeout)
    py_r5 = tmp_path / "r5.py"
    py_r5.write_text(
        "import subprocess\n"
        'subprocess.run(["bc", "-l"])\n'
        'subprocess.run(["seq", "1", "5"])\n'
        'subprocess.run(["timeout", "5", "ls"])\n',
        encoding="utf-8",
    )

    # R6 (text=True / universal_newlines=True without encoding=)
    py_r6 = tmp_path / "r6.py"
    py_r6.write_text(
        "import subprocess\n"
        'subprocess.run(["git", "status"], text=True)\n'
        'subprocess.Popen(["git", "status"], universal_newlines=True)\n'
        'subprocess.check_output(["git", "status"], text=True)\n',
        encoding="utf-8",
    )

    files = [p.name for p in (py_r1, sh_r1, py_r2, sh_r3, py_r3, py_r4, py_r5, py_r6)]
    findings = hygiene_check.scan_platform_assumptions(tmp_path, files=files)
    rules_found = {f["rule"] for f in findings}
    assert rules_found == {"R1", "R2", "R3", "R4", "R5", "R6"}

    # Verify per-file accuracy.
    assert len([f for f in findings if f["file"] == "r1.py" and f["rule"] == "R1"]) == 2
    assert len([f for f in findings if f["file"] == "r1.sh" and f["rule"] == "R1"]) == 1
    assert len([f for f in findings if f["file"] == "r2.py" and f["rule"] == "R2"]) == 2
    assert len([f for f in findings if f["file"] == "r3.sh" and f["rule"] == "R3"]) == 1
    assert len([f for f in findings if f["file"] == "r3.py" and f["rule"] == "R3"]) == 1
    assert len([f for f in findings if f["file"] == "r4.py" and f["rule"] == "R4"]) == 1
    assert len([f for f in findings if f["file"] == "r5.py" and f["rule"] == "R5"]) == 3
    assert len([f for f in findings if f["file"] == "r6.py" and f["rule"] == "R6"]) == 3


def test_v0518_c3_scanner_allows_clean_and_guarded_patterns(tmp_path: pathlib.Path) -> None:
    """Scanner produces zero false positives on shebangs, venv paths, docstrings, guards, and ignore markers."""
    import hygiene_check

    clean_py = tmp_path / "clean.py"
    clean_py.write_text(
        '"""Docstring mentioning /usr/bin/foo and /tmp/bar safely."""\n'
        "import os\n"
        "import subprocess\n"
        "import sys\n"
        "import tempfile\n"
        "\n"
        'HOOK = "#!/bin/sh\\necho ok\\n"\n'
        "TMP = tempfile.gettempdir()\n"
        'subprocess.run([sys.executable, "-V"], text=True, encoding="utf-8", check=True)\n'
        'subprocess.run(["git", "status"], text=False, check=False)\n'
        'if os.name != "nt":\n'
        '    UNIX_TOOL = "/usr/bin/env"\n'
        '    subprocess.run(["python3", "-V"])\n'
        'if os.name == "nt":\n'
        "    pass\n"
        "else:\n"
        '    POSIX_TMP = "/tmp/posix-only"\n'
        'IGNORED = "/usr/local/bin/tool"  # platform-check-ignore\n',
        encoding="utf-8",
    )
    clean_sh = tmp_path / "clean.sh"
    clean_sh.write_text(
        "#!/usr/bin/env bash\n"
        "# comment mentioning /usr/bin/foo and [ -L foo ]\n"
        'if [ -x "$REPO_ROOT/.venv/bin/python" ]; then\n'
        '    PYTHON_BIN="$REPO_ROOT/.venv/bin/python"\n'
        "fi\n"
        'test -L "$TARGET"  # platform-check-ignore\n',
        encoding="utf-8",
    )

    findings = hygiene_check.scan_platform_assumptions(tmp_path, files=["clean.py", "clean.sh"])
    assert findings == [], f"Unexpected false positives: {findings}"


def test_v0518_c3_hygiene_cli_fails_on_platform_violation(tmp_path: pathlib.Path) -> None:
    """hygiene_check.main exits non-zero when a runtime script introduces an R1-R6 violation."""
    import hygiene_check

    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test User")
    bad_script = tmp_path / "runtime" / "scripts" / "bad.py"
    bad_script.parent.mkdir(parents=True)
    bad_script.write_text('import subprocess\nsubprocess.run(["python3", "-V"])\n', encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "add bad script")

    rc = hygiene_check.main(["--repo-root", str(tmp_path)])
    assert rc == 1


# contract: V518-C4
def test_v0518_c4_windows_smoke_marker_ci_and_docs() -> None:
    """Verify windows_smoke marker, windows-latest CI job, template note, and native Windows docs."""
    pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "windows_smoke:" in pyproject_text

    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "windows-smoke:" in ci_text
    assert "runs-on: windows-latest" in ci_text
    assert 'PYTHONIOENCODING: "utf-8"' in ci_text
    assert "python -m pytest -q tests/unit/ -m windows_smoke" in ci_text

    tmpl_ci_text = (REPO_ROOT / "templates" / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "windows-smoke:" in tmpl_ci_text
    assert "windows-latest" in tmpl_ci_text

    for doc_rel in ("README.md", "README.zh-CN.md", "docs/ADOPTION-GUIDE.md"):
        doc_text = (REPO_ROOT / doc_rel).read_text(encoding="utf-8")
        assert "FORGE_PYTHON" in doc_text, f"{doc_rel} missing FORGE_PYTHON guidance"
        assert "WindowsApps" in doc_text, f"{doc_rel} missing Microsoft Store stub guidance"
        assert "windows_smoke" in doc_text, f"{doc_rel} missing windows_smoke command"


import pytest  # noqa: E402


@pytest.mark.windows_smoke
def test_v0518_c4_smoke_utf8_crlf_and_paths(tmp_path: pathlib.Path) -> None:
    """Smoke check UTF-8 I/O, CRLF/LF digest invariance, and path separator normalization."""
    from forge_lib import verify_signals

    sample = tmp_path / "utf8_sample.txt"
    sample.write_bytes("alpha\r\n日本語-✓\r\n".encode("utf-8"))
    raw = sample.read_bytes()
    assert coordination_digest.normalize_lf_bytes(raw) == "alpha\n日本語-✓\n".encode("utf-8")
    assert verify_signals.normalize_rel_path(r".\docs\ADOPTION-GUIDE.md") == "docs/ADOPTION-GUIDE.md"
    assert verify_signals.normalize_rel_path(r"tests\unit\test_v0518_windows_support.py") == (
        "tests/unit/test_v0518_windows_support.py"
    )


@pytest.mark.windows_smoke
def test_v0518_c4_smoke_subprocess_shell_exit_and_timeout(tmp_path: pathlib.Path) -> None:
    """Smoke check cross-platform shell execution, UTF-8 stdout, exit codes, and timeout cleanup."""
    from forge_lib import verify_signals

    ok = verify_signals.run_shell_command(
        f'"{sys.executable}" -c "print(\'win-smoke-✓\')"',
        cwd=tmp_path,
        timeout=15,
    )
    assert ok.returncode == 0
    assert "win-smoke-✓" in ok.stdout

    fail = verify_signals.run_shell_command(
        f'"{sys.executable}" -c "import sys; sys.exit(9)"',
        cwd=tmp_path,
        timeout=15,
    )
    assert fail.returncode == 9

    with pytest.raises(subprocess.TimeoutExpired):
        verify_signals.run_shell_command(
            f'"{sys.executable}" -c "import time; time.sleep(10)"',
            cwd=tmp_path,
            timeout=0.3,
            grace_secs=0.2,
        )


@pytest.mark.windows_smoke
def test_v0518_c4_smoke_cli_guard_init_verify_and_status(tmp_path: pathlib.Path) -> None:
    """Smoke check agateon_forge CLI guard init/verify/check and status flows in an isolated repo."""
    import os

    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "smoke@example.com")
    _git(tmp_path, "config", "user.name", "Smoke Tester")
    _git(tmp_path, "config", "core.autocrlf", "false")
    (tmp_path / "README.md").write_text("# Smoke Repo\n", encoding="utf-8")
    _git(tmp_path, "add", "README.md")
    _git(tmp_path, "commit", "-m", "initial")

    env = dict(os.environ)
    src_path = str(REPO_ROOT / "src")
    env["PYTHONPATH"] = src_path + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"

    def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "agateon_forge.cli", *args],
            cwd=str(tmp_path),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )

    verify_cmd = f'"{sys.executable}" -c "print(\'verify-ok\')"'
    init_res = _run_cli("guard", "init", "--verify-cmd", verify_cmd)
    assert init_res.returncode == 0, init_res.stdout + init_res.stderr

    verify_res = _run_cli("guard", "verify")
    assert verify_res.returncode == 0, verify_res.stdout + verify_res.stderr

    status_res = _run_cli("status", "--brief")
    assert status_res.returncode == 0, status_res.stdout + status_res.stderr


# contract: V518-C5
def test_v0518_c5_v0524_release_contract_guard() -> None:
    """Guard v0.5.24 release invariants across pre-promotion (0.5.23) and promoted (0.5.24) states."""
    import json
    import re

    assert (REPO_ROOT / "RELEASE_POLICY.md").is_file()
    version = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert tuple(int(p) for p in version.split("-", 1)[0].split(".")) >= (0, 5, 24), f"Unexpected VERSION for V518+: {version!r}"

    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if version == "0.5.23":
        assert "## [Unreleased]" in changelog
    else:
        assert "## [0.5.24]" in changelog

    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    assert isinstance(manifest.get("runtime_assets"), list) and manifest["runtime_assets"]

    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    m = re.search(r'TRUSTED_CONTROLLER_SHA:\s*"([0-9a-f]{40})"', ci_text)
    assert m is not None, "ci.yml must pin TRUSTED_CONTROLLER_SHA to a 40-hex commit SHA"

