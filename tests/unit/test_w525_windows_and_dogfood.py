"""Tests for W525-C1: Windows capability probe, forge-loop.py entrypoint, Python quoting, and custom harness shell boundary."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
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

import proto  # noqa: E402
from forge_lib import auto_exec, branch_ops, config_policy, dispatch_ops, init_goal_ops, release_ops, verify_signals  # noqa: E402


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


def _git(repo: pathlib.Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def _init_release_candidate_repo(tmp_path: pathlib.Path, top_verdict_mode: str | object) -> tuple[pathlib.Path, str]:
    """Build an independent minimal Git repo reproducing the V518 583d507 RELEASE.json verdict layout."""
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test User")
    _git(repo, "config", "user.email", "test@example.invalid")

    goal_id = "V518"
    gdir = repo / ".agents" / "goals" / goal_id
    ev_dir = gdir / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)

    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (gdir / "GOAL.md").write_text(
        "# Goal V518\n\n- V518-C1: Application returns expected value.\n",
        encoding="utf-8",
    )
    (gdir / "ACCEPTANCE.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "goal_id": goal_id,
                "obligations": {
                    "V518-C1": {
                        "criterion": "Application returns expected value",
                        "applicability": "REQUIRED",
                        "environment": "TARGET",
                        "independent": True,
                    }
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (gdir / "TASKS.yaml").write_text(
        "tasks:\n"
        "  - id: T101\n"
        "    title: Implement app\n"
        "    status: DONE\n"
        "    clauses:\n"
        "      - V518-C1\n",
        encoding="utf-8",
    )
    (repo / ".agents" / "coordination.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active_goals": {
                    goal_id: {
                        "status": "ACCEPTED",
                        "goal_dir": f".agents/goals/{goal_id}",
                    }
                },
                "leases": {},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: seed product candidate")
    candidate_sha = _git(repo, "rev-parse", "HEAD")

    art_path = ev_dir / "v518-c1.txt"
    art_bytes = b"VALUE=1 observed on target\n"
    art_path.write_bytes(art_bytes)
    art_sha = hashlib.sha256(art_bytes).hexdigest()

    rel_doc: dict[str, object] = {
        "schema_version": 1,
        "goal_id": goal_id,
        "candidate": candidate_sha,
        "results": {
            "V518-C1": {
                "execution": "OBSERVED",
                "verdict": "PASS",
                "environment": "TARGET",
                "entrypoint": "python3 app.py",
                "observation": "VALUE=1 observed on target",
                "producer": "worker-a",
                "verifier": "verifier-b",
                "artifact": f".agents/goals/{goal_id}/evidence/v518-c1.txt",
                "sha256": art_sha,
            }
        },
    }
    if top_verdict_mode != "__OMIT__":
        rel_doc["verdict"] = top_verdict_mode

    (gdir / "RELEASE.json").write_text(json.dumps(rel_doc, indent=2) + "\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: record RELEASE.json receipt")
    head_sha = _git(repo, "rev-parse", "HEAD")
    return repo, head_sha


def test_w525_c2_v518_583d507_accepted_verdict_rejected_by_both_gates(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # contract: W525-C2
    release_ops.bind_facade(proto)
    repo, head_sha = _init_release_candidate_repo(tmp_path, "ACCEPTED")
    monkeypatch.setattr(branch_ops, "_run_authoritative_release_gate", lambda *_a, **_k: [])

    rel_errs = release_ops.check_release(repo, "V518", require_verify_proof=False)
    assert rel_errs, "check_release must reject top-level RELEASE.json verdict='ACCEPTED'"
    assert any("PASS" in e and "ACCEPTED" in e for e in rel_errs)

    branch_res = branch_ops.validate_candidate_acceptance_at_ref(repo, "V518", head_sha)
    assert branch_res["ok"] is False
    assert branch_res["code"] == "CANDIDATE_NOT_PASSED"
    assert branch_res["verdict"] == "ACCEPTED"
    assert any("CANDIDATE_NOT_PASSED" in e and "ACCEPTED" in e for e in branch_res["errors"])


def test_w525_c2_pass_verdict_accepted_consistently_by_both_gates(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # contract: W525-C2
    release_ops.bind_facade(proto)
    repo, head_sha = _init_release_candidate_repo(tmp_path, "PASS")
    monkeypatch.setattr(branch_ops, "_run_authoritative_release_gate", lambda *_a, **_k: [])

    rel_errs = release_ops.check_release(repo, "V518", require_verify_proof=False)
    assert rel_errs == []

    branch_res = branch_ops.validate_candidate_acceptance_at_ref(repo, "V518", head_sha)
    assert branch_res["ok"] is True
    assert branch_res["goal_id"] == "V518"


@pytest.mark.parametrize("bad_verdict", ["ACCEPTED", "FAIL", "REJECT", "", "   ", None, 123, True])
def test_w525_c2_invalid_top_verdicts_rejected_by_both_gates(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_verdict: object,
) -> None:
    # contract: W525-C2
    release_ops.bind_facade(proto)
    repo, head_sha = _init_release_candidate_repo(tmp_path, bad_verdict)
    monkeypatch.setattr(branch_ops, "_run_authoritative_release_gate", lambda *_a, **_k: [])

    assert release_ops.validate_release_top_verdict({"verdict": bad_verdict})
    assert release_ops.check_release(repo, "V518", require_verify_proof=False)

    branch_res = branch_ops.validate_candidate_acceptance_at_ref(repo, "V518", head_sha)
    assert branch_res["ok"] is False
    assert branch_res["code"] == "CANDIDATE_NOT_PASSED"


def test_w525_c2_omitted_verdict_backward_compatible_with_both_gates(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # contract: W525-C2
    release_ops.bind_facade(proto)
    repo, head_sha = _init_release_candidate_repo(tmp_path, "__OMIT__")
    monkeypatch.setattr(branch_ops, "_run_authoritative_release_gate", lambda *_a, **_k: [])

    assert release_ops.validate_release_top_verdict({}) == []
    assert release_ops.check_release(repo, "V518", require_verify_proof=False) == []

    branch_res = branch_ops.validate_candidate_acceptance_at_ref(repo, "V518", head_sha)
    assert branch_res["ok"] is True


def test_w525_c2_protocol_docs_specify_release_verdict_pass() -> None:
    # contract: W525-C2
    rel_doc = (REPO_ROOT / "runtime" / "RELEASE-ACCEPTANCE.md").read_text(encoding="utf-8")
    assert '"verdict": "PASS"' in rel_doc
    assert "ACCEPTED" in rel_doc and "validate_release_top_verdict" in rel_doc

    tmpl_doc = (REPO_ROOT / "runtime" / "TEMPLATES.md").read_text(encoding="utf-8")
    assert '"verdict": "PASS"' in tmpl_doc
    assert "ACCEPTED" in tmpl_doc


def test_w525_c3_v518_t101_t104_deduplicated_covering_cmd_subsumes_all() -> None:
    # contract: W525-C3
    hygiene = "python3 .agents/scripts/hygiene_check.py --strict-contracts"
    unit_w = "pytest -q tests/unit/test_w525_windows_and_dogfood.py"
    win_smoke = "pytest -q -m windows_smoke tests/unit/test_w525_windows_and_dogfood.py"
    full_pytest = "pytest -n auto -q tests/unit/"

    t101 = f"{hygiene}"
    t102 = f"{unit_w}"
    t103 = f"{hygiene} && {unit_w} && {full_pytest}"
    t104 = f"{win_smoke} && {hygiene} && {full_pytest}"

    naive_segs = auto_exec._split_and_only_segments(f"{t103} && {t104}")
    assert naive_segs is not None and len(naive_segs) == 6

    covering = init_goal_ops.deduplicate_verify_cmds([t101, t102, t103, t104])
    cov_segs = auto_exec._split_and_only_segments(covering)
    assert cov_segs is not None and len(cov_segs) == 4
    assert cov_segs.count(full_pytest) == 1

    # Exact contiguous slices with recognized read-only runner prefixes are subsumed;
    # gapped/reordered multi-segment command (t104) is conservatively rejected (W526-C2).
    for tgt in (t101, t102, t103):
        assert auto_exec.verify_cmd_subsumes(covering, tgt) is True, f"Expected covering to subsume {tgt}"
    assert auto_exec.verify_cmd_subsumes(covering, t104) is False


def test_w525_c3_verify_cmd_subsumes_rejects_unsafe_hygiene_missing_and_stateful() -> None:
    # contract: W525-C3
    hygiene = "python3 .agents/scripts/hygiene_check.py --strict-contracts"
    assert auto_exec.verify_cmd_subsumes("pytest -q tests/a.py ; pytest -q tests/b.py", "pytest -q tests/a.py") is False
    assert auto_exec.verify_cmd_subsumes("pytest -q tests/a.py || true", "pytest -q tests/a.py") is False
    assert auto_exec.verify_cmd_subsumes("pytest -q tests/a.py | cat", "pytest -q tests/a.py") is False
    assert auto_exec.verify_cmd_subsumes(f"{hygiene}", f"{hygiene}") is False
    assert auto_exec.verify_cmd_subsumes("pytest -q tests/a.py && pytest -q tests/b.py", "pytest -q tests/a.py && pytest -q tests/c.py") is False
    # Stateful cwd/env mutation and arbitrary preceding commands must never be subsumed (W526-C2)
    assert auto_exec.verify_cmd_subsumes("cd sub && echo ok && pytest -q", "cd sub && pytest -q") is False
    assert auto_exec.verify_cmd_subsumes("export FOO=1 && echo ok && pytest -q", "export FOO=1 && pytest -q") is False
    assert auto_exec.verify_cmd_subsumes("echo pre && cd sub && pytest -q", "cd sub && pytest -q") is False
    # Contiguous slice at index 0 or after recognized read-only runner remains allowed
    assert auto_exec.verify_cmd_subsumes("pytest -q tests/a.py && pytest -q tests/b.py", "pytest -q tests/a.py") is True
    assert auto_exec.verify_cmd_subsumes("pytest -q tests/a.py && pytest -q tests/b.py", "pytest -q tests/b.py") is True


def test_w525_c3_auto_exec_line_budget() -> None:
    # contract: W525-C3
    line_count = len((REPO_ROOT / "runtime" / "scripts" / "forge_lib" / "auto_exec.py").read_text(encoding="utf-8").splitlines())
    assert line_count <= 2000, f"auto_exec.py exceeded 2000-line redline: {line_count}"


def test_w525_c3_release_closure_ordering_docs_and_no_agateon_leaks() -> None:
    # contract: W525-C3
    policy_doc = (REPO_ROOT / "RELEASE_POLICY.md").read_text(encoding="utf-8")
    rel_doc = (REPO_ROOT / "runtime" / "RELEASE-ACCEPTANCE.md").read_text(encoding="utf-8")
    tmpl_doc = (REPO_ROOT / "runtime" / "TEMPLATES.md").read_text(encoding="utf-8")

    for name, text in (
        ("RELEASE_POLICY.md", policy_doc),
        ("runtime/RELEASE-ACCEPTANCE.md", rel_doc),
        ("runtime/TEMPLATES.md", tmpl_doc),
    ):
        assert "--no-archive" in text, f"{name} missing --no-archive closure step"
        assert "source_delivery" in text, f"{name} missing source_delivery distinction"

    for name, text in (
        ("runtime/RELEASE-ACCEPTANCE.md", rel_doc),
        ("runtime/TEMPLATES.md", tmpl_doc),
    ):
        assert "agateon" not in text.lower(), f"{name} must not leak 'agateon'"


def test_w525_c4_forge_install_pure_python_and_preserves_host_state(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # contract: W525-C4
    src_dir = REPO_ROOT / "src"
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))
    from agateon_forge import cli as forge_cli

    host = tmp_path / "host-repo"
    host.mkdir(parents=True, exist_ok=True)
    rc1 = forge_cli.main(["install", "--repo-root", str(host), "--json"])
    assert rc1 == 0
    receipt1 = json.loads(capsys.readouterr().out)
    assert receipt1["ok"] is True
    assert receipt1["installed_assets_count"] > 0
    assert receipt1["config_initialized"] is True
    assert receipt1["coordination_initialized"] is True
    for rel in (
        ".agents/scripts/proto.py",
        ".agents/scripts/forge-loop.py",
        ".agents/config.json",
        ".agents/coordination.json",
        ".agents/forge-install.json",
    ):
        assert (host / rel).is_file(), f"Missing {rel}"

    # Re-install via `forge init runtime` alias must never clobber host config/coord/goals.
    custom_goal = host / ".agents" / "goals" / "G9" / "GOAL.md"
    custom_goal.parent.mkdir(parents=True, exist_ok=True)
    custom_goal.write_text("# Keep me\n", encoding="utf-8")
    cfg_bytes = (host / ".agents" / "config.json").read_bytes()
    coord_bytes = (host / ".agents" / "coordination.json").read_bytes()

    rc2 = forge_cli.main(["--repo-root", str(host), "init", "runtime", "--json"])
    assert rc2 == 0
    receipt2 = json.loads(capsys.readouterr().out)
    assert receipt2["ok"] is True
    assert receipt2["config_initialized"] is False
    assert receipt2["coordination_initialized"] is False
    assert (host / ".agents" / "config.json").read_bytes() == cfg_bytes
    assert (host / ".agents" / "coordination.json").read_bytes() == coord_bytes
    assert custom_goal.read_text(encoding="utf-8") == "# Keep me\n"


def test_w525_c4_release_gate_disables_autocrlf_for_evidence_sha256(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # contract: W525-C4
    repo, head_sha = _init_release_candidate_repo(tmp_path, "PASS")
    _git(repo, "config", "core.autocrlf", "true")

    seen_args: list[tuple[str, ...]] = []
    observed_raw_bytes: list[bytes] = []
    real_git_text = branch_ops._git_text

    def _spy_git_text(r: pathlib.Path, *args: str, **kwargs):
        seen_args.append(args)
        return real_git_text(r, *args, **kwargs)

    def _spy_check_invariants(wt_path: pathlib.Path, **_kwargs):
        ev_file = wt_path / ".agents" / "goals" / "V518" / "evidence" / "v518-c1.txt"
        raw = ev_file.read_bytes()
        observed_raw_bytes.append(raw)
        rel = json.loads((wt_path / ".agents" / "goals" / "V518" / "RELEASE.json").read_text(encoding="utf-8"))
        expected_sha = rel["results"]["V518-C1"]["sha256"]
        assert hashlib.sha256(raw).hexdigest() == expected_sha
        assert b"\r\n" not in raw
        return []

    monkeypatch.setattr(branch_ops, "_git_text", _spy_git_text)
    monkeypatch.setattr(proto, "check_invariants", _spy_check_invariants)

    errs = branch_ops._run_authoritative_release_gate(repo, head_sha)
    assert errs == []
    assert observed_raw_bytes, "check_invariants spy was not invoked"
    worktree_adds = [a for a in seen_args if "worktree" in a and "add" in a]
    assert len(worktree_adds) == 1
    assert worktree_adds[0][:2] == ("-c", "core.autocrlf=false")

