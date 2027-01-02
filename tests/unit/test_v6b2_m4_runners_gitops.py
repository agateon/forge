# contract: V6B2-C4
"""Contract and compatibility tests for Goal V6B2 / T104 (M4 runners heartbeat, gitops sync, thin legacy entrypoints, Thin-Repo paths)."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
for _p in (str(SRC_DIR), str(RUNTIME_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from agateon_forge import cli  # noqa: E402
from agateon_forge.gitops import sync as gitops_sync  # noqa: E402
from agateon_forge.runners import (  # noqa: E402
    HEARTBEAT_INTERVAL_SECONDS,
    ExecutorPlugin,
    StageHeartbeatHook,
    checkpoint_active_stage,
    invoke_executor,
    list_executors,
    register_plugin,
    resolve_executor,
)
from agateon_forge.runners import heartbeat as heartbeat_mod  # noqa: E402
from forge_lib import auto_exec, config_policy, fsm_ops, loop_helpers, verify_signals  # noqa: E402


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def _clean_forge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("FORGE_"):
            monkeypatch.delenv(key, raising=False)


def _git(cwd: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr or proc.stdout}")
    return proc.stdout.strip()


def _init_repo(path: Path, branch: str = "main") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", branch)
    _git(path, "config", "user.name", "Forge Test")
    _git(path, "config", "user.email", "test@example.com")
    return path


def _commit_file(repo: Path, rel: str, content: str, message: str) -> str:
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", rel)
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


# ---------------------------------------------------------------------------
# Runners: explicit plugin registry + 15-second silent heartbeat hook
# ---------------------------------------------------------------------------
@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_heartbeat_is_15s_silent_and_has_no_background_process(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # contract: V6B2-C4
    assert HEARTBEAT_INTERVAL_SECONDS == 15.0
    clock = _Clock()
    events: list[tuple[str, int, float]] = []
    hook = StageHeartbeatHook(
        clock=clock,
        on_beat=lambda ev: events.append((ev.stage, ev.sequence, ev.elapsed_seconds)),
    )
    threads_before = threading.active_count()
    hook.start_stage("silent-stage")
    clock.advance(14.999)
    assert hook.checkpoint() is False
    clock.advance(0.001)
    assert hook.checkpoint() is True
    assert events == [("silent-stage", 1, 15.0)]
    clock.advance(14.5)
    assert hook.checkpoint() is False
    clock.advance(0.6)
    assert hook.checkpoint() is True
    assert [e[1] for e in events] == [1, 2]
    snap = hook.finish_stage()
    assert snap == {
        "stage": "silent-stage",
        "beats": 2,
        "active": False,
        "interval_seconds": 15.0,
        "silent": True,
    }
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
    assert threading.active_count() == threads_before

    source = Path(heartbeat_mod.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }
    assert not {"threading", "multiprocessing", "subprocess", "asyncio", "daemon"} & imported
    with pytest.raises(ValueError):
        StageHeartbeatHook(interval_seconds=0)


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_executor_plugin_registration_is_lightweight_and_mounted(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # contract: V6B2-C4
    builtins = {spec.name: spec for spec in list_executors()}
    assert {"proto", "hygiene", "loop", "connector", "proto-passthrough"}.issubset(builtins)
    for name in ("proto", "hygiene", "loop", "connector"):
        assert builtins[name].heartbeat_hook is not None
        assert builtins[name].heartbeat_hook.interval_seconds == 15.0

    clock = _Clock()
    seen: list[str] = []

    def handler(args: list[str], leading_root: str | None) -> int:
        seen.append(f"{args}:{leading_root}")
        hook = resolve_executor("silent-test-plugin").heartbeat_hook
        assert hook is not None
        hook._clock = clock  # deterministic clock for the 15s boundary
        hook.start_stage("silent-test-plugin")
        clock.advance(15.0)
        assert checkpoint_active_stage("silent-test-plugin") is True
        return 0

    plugin = ExecutorPlugin(
        name="silent-test-plugin",
        handler=handler,
        description="test plugin",
        heartbeat_interval_seconds=15.0,
    )
    spec = register_plugin(plugin)
    assert spec.source == "plugin"
    assert spec.heartbeat_hook is not None and spec.heartbeat_hook.interval_seconds == 15.0
    # Explicit non-replacing registration is lightweight/idempotent (no hidden discovery).
    again = register_plugin(plugin)
    assert again is spec
    rc = invoke_executor("silent-test-plugin", ["a"], "/tmp/root")
    assert rc == 0
    assert seen == ["['a']:/tmp/root"]
    assert resolve_executor("silent-test-plugin").heartbeat_hook.sequence == 1
    assert resolve_executor("missing-plugin") is None
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c4_loop_stage_heartbeat_fires_during_silent_subprocess(tmp_path: Path) -> None:
    # contract: V6B2-C4
    spec = importlib.util.spec_from_file_location("_m4_forge_loop", RUNTIME_SCRIPTS / "forge-loop.py")
    assert spec is not None and spec.loader is not None
    fl = importlib.util.module_from_spec(spec)
    sys.modules["_m4_forge_loop"] = fl
    try:
        spec.loader.exec_module(fl)
    finally:
        sys.modules.pop("_m4_forge_loop", None)

    events: list[tuple[str, int]] = []
    hook = StageHeartbeatHook(interval_seconds=0.05, on_beat=lambda ev: events.append((ev.stage, ev.sequence)))
    threads_before = threading.active_count()
    rc, timed_out, captured = fl._run_harness_subprocess(
        [sys.executable, "-c", "import time; time.sleep(0.45)"],
        cwd=tmp_path,
        env={"PATH": os.environ.get("PATH", "")},
        timeout_secs=10,
        capture_stdout=True,
        heartbeat_hook=hook,
    )
    assert rc == 0 and timed_out is False
    assert captured == ""
    assert len(events) >= 2
    assert all(stage == "harness" for stage, _ in events)
    assert hook.active is False
    assert threading.active_count() == threads_before


# ---------------------------------------------------------------------------
# GitOps: sync layer and CAS-safe push
# ---------------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c4_gitops_sync_fast_forwards_and_never_forces(tmp_path: Path) -> None:
    # contract: V6B2-C4
    bare = tmp_path / "origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare")

    peer = _init_repo(tmp_path / "peer")
    _commit_file(peer, "README.md", "# Demo\n", "init")
    _git(peer, "remote", "add", "origin", str(bare))
    _git(peer, "push", "origin", "main")
    _git(peer, "checkout", "-b", "dev/auto-dev")
    _git(peer, "push", "origin", "dev/auto-dev")

    host = _init_repo(tmp_path / "host")
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "fetch", "origin")
    _git(host, "checkout", "-b", "dev/auto-dev", "origin/dev/auto-dev")

    assert gitops_sync.resolve_integration_branch(host) == "dev/auto-dev"
    noop = gitops_sync.sync_integration_branch(host)
    assert noop["ok"] is True and noop["changed"] is False

    peer_head = _commit_file(peer, "feature.txt", "one\n", "peer advance")
    _git(peer, "push", "origin", "dev/auto-dev")
    synced = gitops_sync.sync_integration_branch(host)
    assert synced["ok"] is True and synced["changed"] is True
    assert synced["after_sha"] == peer_head
    assert _git(host, "rev-parse", "HEAD") == peer_head

    # Divergent local commit must fail closed with NON_FAST_FORWARD and never reset/force.
    local_div = _commit_file(host, "local.txt", "local\n", "local diverge")
    _commit_file(peer, "feature.txt", "two\n", "peer advance 2")
    _git(peer, "push", "origin", "dev/auto-dev")
    remote_tip = _git(peer, "rev-parse", "HEAD")
    failed = gitops_sync.sync_integration_branch(host)
    assert failed["ok"] is False and failed["error_code"] == "NON_FAST_FORWARD"
    assert _git(host, "rev-parse", "HEAD") == local_div
    assert local_div != remote_tip

    _git(host, "checkout", "-b", "side-branch", "dev/auto-dev")
    wrong = gitops_sync.sync_integration_branch(host)
    assert wrong["ok"] is False and wrong["error_code"] == "WRONG_BRANCH"
    assert _git(host, "rev-parse", "HEAD") == local_div


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c4_gitops_push_cas_enforces_expected_head_and_non_force(tmp_path: Path) -> None:
    # contract: V6B2-C4
    bare = tmp_path / "cas-origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare")
    host = _init_repo(tmp_path / "cas-host")
    initial = _commit_file(host, "README.md", "# CAS\n", "init")
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "push", "origin", "HEAD:refs/heads/main")

    # Auto-create integration branch tip in bare remote, then verify expected-head CAS.
    _commit_file(host, "a.txt", "a\n", "advance")
    dry = gitops_sync.push_cas(host, branch="main", expected_remote_sha=initial, dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True and dry["pushed"] is False
    pushed = gitops_sync.push_cas(host, branch="main", expected_remote_sha=initial)
    assert pushed["ok"] is True and pushed["pushed"] is True
    assert pushed["remote_sha"] == pushed["local_sha"]

    # Remote moved behind our back -> expected-head mismatch blocks push.
    other = _init_repo(tmp_path / "cas-other")
    _git(other, "remote", "add", "origin", str(bare))
    _git(other, "fetch", "origin")
    _git(other, "checkout", "-b", "main", "origin/main")
    _commit_file(other, "b.txt", "b\n", "remote move")
    _git(other, "push", "origin", "main")
    moved_tip = _git(other, "rev-parse", "HEAD")

    _commit_file(host, "c.txt", "c\n", "local move")
    stale = gitops_sync.push_cas(host, branch="main", expected_remote_sha=pushed["remote_sha"])
    assert stale["ok"] is False and stale["error_code"] == "REMOTE_HEAD_MOVED"
    assert _git(bare, "rev-parse", "refs/heads/main") == moved_tip

    # Fetching remote shows local is not descendant of remote -> non-fast-forward rejection.
    _git(host, "fetch", "origin")
    non_ff = gitops_sync.push_cas(host, branch="main")
    assert non_ff["ok"] is False and non_ff["error_code"] == "NON_FAST_FORWARD"
    assert _git(bare, "rev-parse", "refs/heads/main") == moved_tip


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_gitops_runtime_asset_mirror_enforces_executable_mode(tmp_path: Path) -> None:
    # contract: V6B2-C4
    manifest = {
        "schema_version": 1,
        "runtime_assets": [
            {"src": "runtime/scripts/tool.py", "dst": ".agents/scripts/tool.py", "executable": True},
            {"src": "runtime/scripts/helper.txt", "dst": ".agents/scripts/helper.txt", "executable": False},
        ],
    }
    _init_repo(tmp_path)
    (tmp_path / "runtime" / "scripts").mkdir(parents=True)
    (tmp_path / "runtime" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "runtime" / "scripts" / "tool.py").write_text("print(1)\n", encoding="utf-8")
    (tmp_path / "runtime" / "scripts" / "helper.txt").write_text("helper\n", encoding="utf-8")
    (tmp_path / ".agents" / "scripts").mkdir(parents=True)
    tool_dst = tmp_path / ".agents" / "scripts" / "tool.py"
    helper_dst = tmp_path / ".agents" / "scripts" / "helper.txt"
    tool_dst.write_bytes(b"print(1)\n")
    helper_dst.write_bytes(b"helper\n")
    tool_dst.chmod(0o644)
    helper_dst.chmod(0o755)

    dry = gitops_sync.mirror_runtime_assets(tmp_path, dry_run=True)
    assert dry["ok"] is True
    assert sorted(dry["updated"]) == [".agents/scripts/helper.txt", ".agents/scripts/tool.py"]
    assert tool_dst.stat().st_mode & 0o111 == 0

    repaired = gitops_sync.mirror_runtime_assets(tmp_path)
    assert repaired["ok"] is True
    assert sorted(repaired["updated"]) == [".agents/scripts/helper.txt", ".agents/scripts/tool.py"]
    assert repaired["unchanged_count"] == 0
    assert tool_dst.stat().st_mode & 0o111 == 0o111
    assert helper_dst.stat().st_mode & 0o111 == 0

    second = gitops_sync.mirror_runtime_assets(tmp_path)
    assert second["ok"] is True
    assert second["updated"] == [] and second["unchanged_count"] == 2


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_gitops_branch_resolution_matches_config_policy_authority(tmp_path: Path) -> None:
    # contract: V6B2-C4
    bare = tmp_path / "pattern-origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare")

    peer = _init_repo(tmp_path / "pattern-peer", "dev/goal/G1")
    (peer / ".agents").mkdir()
    (peer / ".agents" / "config.json").write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "integration_branch_patterns": ["dev/goal/*"],
                "integration_branches": ["dev/auto-dev"],
            }
        ),
        encoding="utf-8",
    )
    _commit_file(peer, "README.md", "# Demo\n", "init")
    _git(peer, "remote", "add", "origin", str(bare))
    _git(peer, "push", "origin", "dev/goal/G1")

    host = _init_repo(tmp_path / "pattern-host")
    (host / ".agents").mkdir()
    (host / ".agents" / "config.json").write_text(
        json.dumps(
            {
                "integration_branch": "dev/auto-dev",
                "integration_branch_patterns": ["dev/goal/*"],
                "integration_branches": ["dev/auto-dev"],
            }
        ),
        encoding="utf-8",
    )
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "fetch", "origin")
    _git(host, "checkout", "-b", "dev/goal/G1", "origin/dev/goal/G1")

    assert config_policy.resolve_effective_integration_branch(host) == "dev/goal/G1"
    assert gitops_sync.resolve_integration_branch(host) == "dev/goal/G1"
    assert loop_helpers.integration_branch(host) == "dev/goal/G1"

    peer_head = _commit_file(peer, "feature.txt", "one\n", "peer advance")
    _git(peer, "push", "origin", "dev/goal/G1")
    assert loop_helpers.sync_integration(host) is True
    assert _git(host, "rev-parse", "HEAD") == peer_head


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_cli_loop_help_and_invalid_args_never_fetch_before_validation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C4
    host = _init_repo(tmp_path / "loop_offline", "dev/auto-dev")
    _commit_file(host, "README.md", "# Offline\n", "init")
    _git(host, "remote", "add", "origin", str(tmp_path / "missing-origin.git"))
    (host / ".agents").mkdir()
    (host / ".agents" / "config.json").write_text(
        json.dumps({"integration_branch": "dev/auto-dev"}), encoding="utf-8"
    )

    rc_invalid = cli.main(["--repo-root", str(host), "loop", "--definitely-invalid", "--json"])
    invalid_out = capsys.readouterr().out
    invalid_payload = json.loads(invalid_out)
    assert rc_invalid == 2
    assert invalid_payload["ok"] is False
    assert "git fetch" not in invalid_out
    assert "missing-origin" not in invalid_out

    rc_help = cli.main(["--repo-root", str(host), "loop", "--help"])
    help_capture = capsys.readouterr()
    assert rc_help == 0
    assert "usage:" in help_capture.out.lower()
    assert "missing-origin" not in help_capture.out + help_capture.err


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_thin_and_vendored_recovery_diagnostics_use_resolved_commands(tmp_path: Path) -> None:
    # contract: V6B2-C4
    thin = tmp_path / "thin_diag"
    thin.mkdir()
    ok_c, err_c = loop_helpers.preflight_harness(
        "codex", "", which_fn=lambda name: None, repo_root=thin
    )
    assert ok_c is False
    assert ".agents/scripts/proto.py" not in err_c
    assert ("-m agateon_forge proto driver-begin" in err_c) or ("forge proto driver-begin" in err_c)

    vendored = tmp_path / "vendored_diag"
    (vendored / ".agents" / "scripts").mkdir(parents=True)
    (vendored / ".agents" / "scripts" / "proto.py").write_text("# stub\n", encoding="utf-8")
    ok_v, err_v = loop_helpers.preflight_harness(
        "codex", "", which_fn=lambda name: None, repo_root=vendored
    )
    assert ok_v is False
    assert ".agents/scripts/proto.py driver-begin" in err_v

    for root, expect_legacy in ((thin, False), (vendored, True)):
        (root / ".agents" / "goals" / "G1").mkdir(parents=True, exist_ok=True)
        (root / ".agents" / "coordination.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "fencing_token": 1,
                    "active_goals": {"G1": {"status": "IN_PROGRESS", "goal_dir": ".agents/goals/G1"}},
                    "leases": {},
                    "resources": {},
                }
            ),
            encoding="utf-8",
        )
        errs = fsm_ops.validate_verify_receipt(root, "T1", {"verify_cmd": "true"}, goal_id="G1")
        assert len(errs) == 1
        assert "run-verify --task-id T1" in errs[0]
        assert (".agents/scripts/proto.py" in errs[0]) is expect_legacy


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c4_gitops_runtime_asset_mirror_is_deterministic(tmp_path: Path) -> None:
    # contract: V6B2-C4
    manifest = {
        "schema_version": 1,
        "runtime_assets": [
            {"src": "runtime/scripts/proto.py", "dst": ".agents/scripts/proto.py", "executable": True},
            {"src": "runtime/PROTOCOL.md", "dst": ".agents/PROTOCOL.md", "executable": False},
        ],
    }
    _init_repo(tmp_path)
    (tmp_path / "runtime" / "scripts").mkdir(parents=True)
    (tmp_path / "runtime" / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "runtime" / "scripts" / "proto.py").write_text("print(1)\n", encoding="utf-8")
    (tmp_path / "runtime" / "PROTOCOL.md").write_text("# P\n", encoding="utf-8")

    dry = gitops_sync.mirror_runtime_assets(tmp_path, dry_run=True)
    assert dry["ok"] is True and len(dry["updated"]) == 2
    assert not (tmp_path / ".agents" / "scripts" / "proto.py").exists()

    first = gitops_sync.mirror_runtime_assets(tmp_path)
    assert first["ok"] is True and sorted(first["updated"]) == [
        ".agents/PROTOCOL.md",
        ".agents/scripts/proto.py",
    ]
    assert (tmp_path / ".agents" / "scripts" / "proto.py").read_bytes() == b"print(1)\n"
    assert (tmp_path / ".agents" / "scripts" / "proto.py").stat().st_mode & 0o111
    second = gitops_sync.mirror_runtime_assets(tmp_path)
    assert second["ok"] is True and second["updated"] == [] and second["unchanged_count"] == 2


# ---------------------------------------------------------------------------
# Thin legacy runtime scripts + Thin-Repo path assumptions
# ---------------------------------------------------------------------------
@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_legacy_runtime_entrypoints_are_thin_and_manifested() -> None:
    # contract: V6B2-C4
    thin_budgets = {
        "proto.py": 320,
        "hygiene_check.py": 40,
        "connector_turn.py": 40,
        "forge-loop.py": 40,
        "forge-loop.sh": 40,
        "init.sh": 40,
    }
    for name, budget in thin_budgets.items():
        path = RUNTIME_SCRIPTS / name
        assert path.is_file(), f"Missing runtime entrypoint {name}"
        lines = len(path.read_text(encoding="utf-8").splitlines())
        assert lines <= budget, f"{name} is not thin ({lines} lines > {budget})"

    assert "forge_lib.hygiene_impl" in (RUNTIME_SCRIPTS / "hygiene_check.py").read_text(encoding="utf-8")
    assert "forge_lib.connector_turn_impl" in (RUNTIME_SCRIPTS / "connector_turn.py").read_text(encoding="utf-8")
    assert "forge_loop_impl.py" in (RUNTIME_SCRIPTS / "forge-loop.py").read_text(encoding="utf-8")

    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    srcs = {entry["src"] for entry in manifest["runtime_assets"]}
    for required in (
        "runtime/scripts/forge_lib/stage_heartbeat.py",
        "runtime/scripts/forge_lib/hygiene_impl.py",
        "runtime/scripts/forge_lib/connector_turn_impl.py",
        "runtime/scripts/forge_lib/forge_loop_impl.py",
    ):
        assert required in srcs
        assert (REPO_ROOT / required).is_file()


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_runtime_command_resolution_has_no_thin_legacy_paths(tmp_path: Path) -> None:
    # contract: V6B2-C4
    thin = _init_repo(tmp_path / "thin_cmd")
    vendored = _init_repo(tmp_path / "vendored_cmd")
    (vendored / ".agents" / "scripts").mkdir(parents=True)
    for name in ("proto.py", "hygiene_check.py", "connector_turn.py", "forge-loop.py", "forge-loop.sh"):
        (vendored / ".agents" / "scripts" / name).write_text("# stub\n", encoding="utf-8")

    for kind, sub in (("proto", "proto"), ("hygiene", "hygiene"), ("connector", "connector"), ("loop", "loop")):
        thin_cmd = config_policy.resolve_runtime_command(
            thin, kind, which_fn=lambda name: "/usr/bin/forge" if name == "forge" else None, is_win=False
        )
        assert thin_cmd == f"forge {sub}"
        assert ".agents/scripts/" not in thin_cmd

        no_cli_cmd = config_policy.resolve_runtime_command(
            thin, kind, which_fn=lambda name: None, is_win=False
        )
        assert no_cli_cmd == f"python3 -m agateon_forge {sub}"
        assert ".agents/scripts/" not in no_cli_cmd

        vendored_cmd = config_policy.resolve_runtime_command(
            vendored, kind, which_fn=lambda name: None, is_win=False
        )
        assert ".agents/scripts/" in vendored_cmd

    assert config_policy.resolve_runtime_command(
        vendored, "loop", which_fn=lambda name: "/bin/sh" if name == "sh" else None, is_win=False
    ) == "sh .agents/scripts/forge-loop.sh"
    assert config_policy.resolve_runtime_command(
        vendored, "loop", which_fn=lambda name: None, is_win=False
    ) == "python3 .agents/scripts/forge-loop.py"
    assert config_policy.resolve_runtime_command(
        vendored, "loop", which_fn=lambda name: "/bin/sh" if name == "sh" else None, is_win=True
    ) == "python3 .agents/scripts/forge-loop.py"

    contract_thin = auto_exec.build_execution_contract(
        action="DISPATCH",
        project_action="EXECUTE_SLICE",
        execution_mode="AGENT",
        mode="IMPLEMENT",
        task_id="T101",
        goal_id="G1",
        fencing_token=1,
        next_epoch=1,
        branch="dev/auto-dev",
        worker_owner="worker",
        write_scope=["app.py"],
        verify_cmd="pytest -q",
        repo_root=thin,
    )
    assert ".agents/scripts/" not in json.dumps(contract_thin["required_gates"])
    assert any(
        (gate.startswith("forge proto check") or "-m agateon_forge proto check" in gate)
        for gate in contract_thin["required_gates"]
    )

    contract_vendored = auto_exec.build_execution_contract(
        action="DISPATCH",
        project_action="EXECUTE_SLICE",
        execution_mode="AGENT",
        mode="IMPLEMENT",
        task_id="T101",
        goal_id="G1",
        fencing_token=1,
        next_epoch=1,
        branch="dev/auto-dev",
        worker_owner="worker",
        write_scope=["app.py"],
        verify_cmd="pytest -q",
        repo_root=vendored,
    )
    assert "python3 .agents/scripts/proto.py check" in contract_vendored["required_gates"]


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_review_regressions_invariant_hint_mirror_parity_and_import_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # contract: V6B2-C4
    thin = tmp_path / "thin_regression"
    thin.mkdir()
    vendored = tmp_path / "vendored_regression"
    (vendored / ".agents" / "scripts").mkdir(parents=True)
    (vendored / ".agents" / "scripts" / "proto.py").write_text("# stub\n", encoding="utf-8")

    missing_cmd = ["python3 -c 'print(1)'"]
    monkeypatch.setattr(config_policy.shutil, "which", lambda name: None)
    thin_errors = verify_signals.check_invariant_results_complete(missing_cmd, [], "T104", repo_root=thin)
    assert len(thin_errors) == 1
    assert "missing required invariant_cmd result" in thin_errors[0]
    assert "python3 -m agateon_forge proto run-verify --task-id T104" in thin_errors[0]
    assert ".agents/scripts/" not in thin_errors[0]

    monkeypatch.setattr(
        config_policy.shutil, "which", lambda name: "/usr/local/bin/forge" if name == "forge" else None
    )
    thin_cli_errors = verify_signals.check_invariant_results_complete(missing_cmd, [], "T104", repo_root=thin)
    assert len(thin_cli_errors) == 1
    assert "forge proto run-verify --task-id T104" in thin_cli_errors[0]
    assert ".agents/scripts/" not in thin_cli_errors[0]

    vendored_errors = verify_signals.check_invariant_results_complete(missing_cmd, [], "T104", repo_root=vendored)
    assert len(vendored_errors) == 1
    assert "python3 .agents/scripts/proto.py run-verify --task-id T104" in vendored_errors[0]
    fallback_errors = verify_signals.check_invariant_results_complete(missing_cmd, [], "T104")
    assert len(fallback_errors) == 1 and "missing required invariant_cmd result" in fallback_errors[0]

    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    runtime_assets = manifest["runtime_assets"]
    assert runtime_assets, "manifest must include runtime assets"
    drift = [
        entry["dst"]
        for entry in runtime_assets
        if (REPO_ROOT / entry["src"]).read_bytes() != (REPO_ROOT / entry["dst"]).read_bytes()
    ]
    assert drift == [], f"runtime -> .agents manifest drift: {drift}"

    for rel in (
        "runtime/scripts/forge_lib/connector_turn_impl.py",
        "runtime/scripts/forge_lib/forge_loop_impl.py",
    ):
        tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"), filename=rel)
        imported = {
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        } | {
            node.module.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0
        }
        assert "proto" not in imported, f"{rel} must receive proto from the legacy entrypoint, not import it directly"


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c4_thin_repo_runtime_resolution_and_entrypoints_compat(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C4
    thin = _init_repo(tmp_path / "thin_host")
    (thin / "README.md").write_text("# Thin Host\n", encoding="utf-8")
    _git(thin, "add", "README.md")
    _git(thin, "commit", "-m", "init")
    assert cli.main(["install", "--repo-root", str(thin), "--json"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is True and receipt["install_mode"] == "thin"
    assert not (thin / ".agents" / "scripts").exists()

    sim = {"git": "/usr/bin/git", "codex": "/usr/bin/codex", "forge": "/usr/bin/forge", "crontab": "/usr/bin/crontab"}
    probe = config_policy.probe_capabilities(thin, check_remote=False, which_fn=lambda name: sim.get(name))
    rr = probe["runtime_resolution"]
    assert rr["control_plane"] == "external_loop"
    assert ".agents/scripts/" not in json.dumps(rr)
    assert rr["driver_command"].startswith("forge loop --driver-managed")

    # Unified Thin-Repo CLI still runs proto/hygiene without any vendored scripts.
    assert cli.main(["proto", "--repo-root", str(thin), "check"]) == 0
    capsys.readouterr()
    assert cli.main(["hygiene", "--repo-root", str(thin)]) == 0
    capsys.readouterr()

    # Thin-Repo init-goal also generates canonical packaged verification commands (never legacy paths).
    spec_file = thin / ".tmp" / "m4_goal_spec.json"
    spec_file.parent.mkdir(parents=True, exist_ok=True)
    spec_file.write_text(
        json.dumps(
            {
                "goal_id": "GM4",
                "title": "Thin Goal",
                "clauses": [{"id": "GM4-C1", "text": "works"}],
                "tasks": [
                    {
                        "id": "T101",
                        "title": "work",
                        "write_scope": ["app.py"],
                        "verify_cmd": "python3 -c 'print(1)'",
                        "clauses": ["GM4-C1"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert cli.main(
        [
            "proto",
            "--repo-root",
            str(thin),
            "init-goal",
            "--from-json",
            str(spec_file),
            "--acceptance-mode",
            "bootstrap",
            "--json",
        ]
    ) == 0
    capsys.readouterr()
    tasks_text = (thin / ".agents" / "goals" / "GM4" / "TASKS.yaml").read_text(encoding="utf-8")
    assert ".agents/scripts/" not in tasks_text

    # Vendored offline install still ships executable standalone entrypoints that work without the package.
    vendored = _init_repo(tmp_path / "vendored_host")
    assert cli.main(["install", "--mode", "vendored", "--repo-root", str(vendored), "--json"]) == 0
    capsys.readouterr()
    for rel in (
        ".agents/scripts/proto.py",
        ".agents/scripts/hygiene_check.py",
        ".agents/scripts/connector_turn.py",
        ".agents/scripts/forge_lib/stage_heartbeat.py",
        ".agents/scripts/forge_lib/hygiene_impl.py",
        ".agents/scripts/forge_lib/connector_turn_impl.py",
        ".agents/scripts/forge_lib/forge_loop_impl.py",
        ".agents/scripts/forge_lib/gitops_sync.py",
    ):
        assert (vendored / rel).is_file(), f"missing vendored asset {rel}"
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proto_proc = subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", "--repo-root", ".", "check"],
        cwd=vendored,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proto_proc.returncode == 0, proto_proc.stdout + proto_proc.stderr
    hygiene_proc = subprocess.run(
        [sys.executable, ".agents/scripts/hygiene_check.py", "--repo-root", "."],
        cwd=vendored,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert hygiene_proc.returncode == 0, hygiene_proc.stdout + hygiene_proc.stderr


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_thin_t999_module_form_verify_command_is_meta_release(tmp_path: Path) -> None:
    # contract: V6B2-C4
    thin = _init_repo(tmp_path / "thin_t999")
    proto_cmd = config_policy.resolve_runtime_command(
        thin, "proto", which_fn=lambda name: None, is_win=False
    )
    assert proto_cmd == "python3 -m agateon_forge proto"
    generated = f"{proto_cmd} check --require-release"
    assert generated == "python3 -m agateon_forge proto check --require-release"
    assert auto_exec.is_meta_release_verify_cmd("T999", generated) is True
    for cmd in (
        "python -m agateon_forge proto check --require-release",
        "python3 -m agateon_forge proto check --require-release --allow-pending-release-task --json",
        "python.exe -m agateon_forge proto check --require-release",
        "forge proto check --require-release",
        "python3 .agents/scripts/proto.py check --require-release",
    ):
        assert auto_exec.is_meta_release_verify_cmd("T999", cmd) is True, cmd
    for bad_task, cmd in (
        ("T998", generated),
        ("T999", "python3 -m agateon_forge check --require-release"),
        ("T999", "python3 -m other_forge proto check --require-release"),
        ("T999", "python3 -m agateon_forge proto check"),
        ("T999", f"{generated} --evil"),
        ("T999", f"{generated}; true"),
    ):
        assert auto_exec.is_meta_release_verify_cmd(bad_task, cmd) is False, cmd


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c4_shared_skill_guidance_has_no_thin_repo_hardcoded_scripts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C4
    runtime_skill = (REPO_ROOT / "runtime/skills/autodev-protocol/SKILL.md").read_bytes()
    assert len(runtime_skill) <= 12089
    text = runtime_skill.decode("utf-8")
    assert ".agents/scripts/" not in text
    for token in (
        "forge proto",
        "forge loop",
        "proto.py probe-capabilities",
        "project-decide",
        "init.sh",
    ):
        assert token in text, token

    # setup-host installs the bundled Thin-Repo-safe guidance globally.
    home = tmp_path / "host-home"
    assert cli.main(["setup-host", "--home", str(home), "--json"]) == 0
    capsys.readouterr()
    for rel in (
        ".claude/skills/autodev-protocol/SKILL.md",
        ".codex/skills/autodev-protocol/SKILL.md",
    ):
        installed = (home / rel).read_bytes()
        assert installed == runtime_skill
        assert b".agents/scripts/" not in installed

    # Both skill trees ship Thin-Repo-safe guidance with zero legacy .agents/scripts/ references.
    for skills_root in (REPO_ROOT / "runtime" / "skills", REPO_ROOT / ".agents" / "skills"):
        skill_files = sorted(path for path in skills_root.rglob("*") if path.is_file())
        assert skill_files, f"expected skill assets under {skills_root}"
        for skill_file in skill_files:
            assert ".agents/scripts/" not in skill_file.read_text(encoding="utf-8"), skill_file

    # Vendored assets mirror the manifest byte-for-byte so Thin-Repo-safe runtime behavior
    # ships identically through .agents/.
    manifest = json.loads((REPO_ROOT / "runtime" / "manifest.json").read_text(encoding="utf-8"))
    full_assets = manifest["runtime_assets"]
    assert full_assets, "manifest must include runtime assets"
    asset_drift = [
        entry["dst"]
        for entry in full_assets
        if (REPO_ROOT / entry["src"]).read_bytes() != (REPO_ROOT / entry["dst"]).read_bytes()
    ]
    assert asset_drift == [], f"runtime -> .agents manifest drift: {asset_drift}"

    # Root committed controller assets remain pinned to the trusted controller SHA.
    parity = subprocess.run(
        [sys.executable, "scripts/sync_controller.py", "--check", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert parity.returncode == 0, parity.stdout + parity.stderr
    payload = json.loads(parity.stdout)
    assert payload["ok"] is True and payload["code"] == "OK"

    controller = json.loads((REPO_ROOT / ".agents/controller-version.json").read_text(encoding="utf-8"))
    assert len(str(controller.get("controller_sha") or "")) == 40
