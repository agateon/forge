# contract: V6B2-C2
"""Contract tests for Goal V6B2 / T102 (M2 atomic ledger, settlement, JSON/schema CLI)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src"
RUNTIME_SCRIPTS = REPO_ROOT / "runtime" / "scripts"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agateon_forge import cli  # noqa: E402
from agateon_forge.cli import composition  # noqa: E402
from agateon_forge.engine import settlement as settlement_engine  # noqa: E402
from agateon_forge.store import atomic as atomic_mod  # noqa: E402
from agateon_forge.store.ledger import (  # noqa: E402
    AtomicLedger,
    LedgerCorruptionError,
    LedgerLockTimeout,
    default_coordination_payload,
)


@pytest.fixture(autouse=True)
def _clean_forge_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("FORGE_"):
            monkeypatch.delenv(key, raising=False)


def _load_runtime_state_store():
    path = RUNTIME_SCRIPTS / "forge_lib" / "state_store.py"
    spec = importlib.util.spec_from_file_location("_v6b2_m2_state_store", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def _init_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Forge Test")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    return repo


def _read_json_out(capsys: pytest.CaptureFixture[str]) -> tuple[int, dict]:
    captured = capsys.readouterr()
    return 0, json.loads(captured.out)


# ---------------------------------------------------------------------------
# Atomic ledger primitives
# ---------------------------------------------------------------------------
@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c2_atomic_write_preserves_old_state_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # contract: V6B2-C2
    target = tmp_path / "state.json"
    atomic_mod.atomic_write_json(target, {"version": 1, "fencing_token": 5})
    original = target.read_bytes()
    assert json.loads(original)["fencing_token"] == 5

    real_replace = os.replace

    def _boom(src: str, dst: str) -> None:
        raise OSError("simulated crash before replace")

    monkeypatch.setattr(atomic_mod.os, "replace", _boom)
    with pytest.raises(atomic_mod.AtomicWriteError):
        atomic_mod.atomic_write_json(target, {"version": 1, "fencing_token": 99})
    monkeypatch.setattr(atomic_mod.os, "replace", real_replace)

    assert target.read_bytes() == original
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c2_file_lock_excludes_concurrent_writer_and_recovers_stale_lock(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C2
    lock_path = tmp_path / ".coordination.lock"
    with atomic_mod.file_lock(lock_path):
        with pytest.raises(LedgerLockTimeout):
            with atomic_mod.file_lock(lock_path, timeout_seconds=0.05, stale_after_seconds=300.0):
                pass

    lock_path.write_text('{"pid": 1}', encoding="utf-8")
    old = time.time() - 100
    os.utime(lock_path, (old, old))
    with atomic_mod.file_lock(lock_path, timeout_seconds=0.5, stale_after_seconds=1.0):
        assert lock_path.is_file()
    assert not lock_path.exists()


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c2_file_lock_releases_on_holder_death_without_unlink_race(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C2
    # Regression for the stale-recovery check-then-unlink race: a dead holder
    # must release its kernel lock without another contender unlinking a fresh
    # lock, even when the on-disk lock file age is far below stale_after_seconds.
    lock_path = tmp_path / ".coordination.lock"
    child_code = r"""
import sys, time
sys.path.insert(0, "src")
from pathlib import Path
from agateon_forge.store import atomic
with atomic.file_lock(Path(sys.argv[1]), timeout_seconds=5.0, stale_after_seconds=300.0):
    print("LOCKED", flush=True)
    time.sleep(30)
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", child_code, str(lock_path)],
        cwd=REPO_ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready = proc.stdout.readline().strip() if proc.stdout is not None else ""
        assert ready == "LOCKED", proc.stderr.read() if proc.stderr is not None else ""
        before = os.stat(lock_path)

        with pytest.raises(LedgerLockTimeout):
            with atomic_mod.file_lock(lock_path, timeout_seconds=0.2, stale_after_seconds=300.0):
                pass
        after = os.stat(lock_path)
        assert (before.st_dev, before.st_ino) == (after.st_dev, after.st_ino)

        proc.kill()
        proc.wait(timeout=10)
        with atomic_mod.file_lock(lock_path, timeout_seconds=1.0, stale_after_seconds=300.0):
            assert lock_path.is_file()
        assert not lock_path.exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


# ---------------------------------------------------------------------------
# Idempotent bootstrap
# ---------------------------------------------------------------------------
@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c2_bootstrap_is_idempotent_and_preserves_existing_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C2
    repo = _init_repo(tmp_path, "bootstrap_ok")
    rc = cli.main(["--repo-root", str(repo), "bootstrap", "--json"])
    assert rc == 0
    first = json.loads(capsys.readouterr().out)
    assert first["ok"] is True
    assert first["created"] is True
    assert first["status"] == "initialized"
    coord_path = repo / ".agents" / "coordination.json"
    assert coord_path.is_file()
    assert (repo / ".agents" / "goals" / ".gitkeep").is_file()
    assert not (repo / ".agents" / "lock.json").exists()
    first_bytes = coord_path.read_bytes()
    assert first["coordination_sha256"] == hashlib.sha256(first_bytes).hexdigest()

    rc2 = cli.main(["--repo-root", str(repo), "bootstrap", "--json"])
    assert rc2 == 0
    second = json.loads(capsys.readouterr().out)
    assert second["ok"] is True
    assert second["created"] is False
    assert second["idempotent_replay"] is True
    assert second["status"] == "already_initialized"
    assert second["coordination_sha256"] == first["coordination_sha256"]
    assert coord_path.read_bytes() == first_bytes
    coord = json.loads(coord_path.read_text(encoding="utf-8"))
    assert coord["active_goals"] == {}
    assert coord["committed_tx_ids"] == []

    custom_repo = _init_repo(tmp_path, "bootstrap_preserve")
    custom_path = custom_repo / ".agents" / "coordination.json"
    custom_path.parent.mkdir(parents=True)
    custom_payload = default_coordination_payload()
    custom_payload["fencing_token"] = 12
    custom_payload["active_goals"] = {"G1": {"status": "ACTIVE", "goal_dir": ".agents/goals/G1"}}
    custom_bytes = (json.dumps(custom_payload, indent=4) + "\n").encode("utf-8")
    custom_path.write_bytes(custom_bytes)
    receipt = AtomicLedger(custom_repo).bootstrap()
    assert receipt["created"] is False
    assert receipt["fencing_token"] == 12
    assert custom_path.read_bytes() == custom_bytes

    legacy_repo = _init_repo(tmp_path, "bootstrap_legacy")
    legacy_lock = legacy_repo / ".agents" / "lock.json"
    legacy_lock.parent.mkdir(parents=True)
    legacy_lock.write_text(json.dumps({"status": "halted", "fencing_token": 3}) + "\n", encoding="utf-8")
    legacy_receipt = AtomicLedger(legacy_repo).bootstrap()
    assert legacy_receipt["legacy_preserved"] is True
    assert legacy_receipt["created"] is False
    assert not (legacy_repo / ".agents" / "coordination.json").exists()


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c2_bootstrap_rejects_corrupt_coordination_without_overwrite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C2
    repo = _init_repo(tmp_path, "bootstrap_corrupt")
    coord_path = repo / ".agents" / "coordination.json"
    coord_path.parent.mkdir(parents=True)
    corrupt_bytes = b'{"schema_version": 1, "fencing_token":'
    coord_path.write_bytes(corrupt_bytes)

    rc = cli.main(["--repo-root", str(repo), "bootstrap", "--json"])
    assert rc == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error_code"] == "COORDINATION_CORRUPT"
    assert "hint" in payload and "--schema" in payload["hint"]
    assert coord_path.read_bytes() == corrupt_bytes
    with pytest.raises(LedgerCorruptionError):
        AtomicLedger(repo).bootstrap()


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c2_runtime_state_store_writes_coordination_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # contract: V6B2-C2
    state_store = _load_runtime_state_store()
    coord = tmp_path / ".agents" / "coordination.json"
    coord.parent.mkdir(parents=True)
    coord.write_text('{"fencing_token": 1}\n', encoding="utf-8")
    original = coord.read_bytes()

    def _boom(src: str, dst: str) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(state_store.os, "replace", _boom)
    with pytest.raises(OSError):
        state_store.save_coordination(tmp_path, {"fencing_token": 2})
    assert coord.read_bytes() == original
    assert [p.name for p in coord.parent.iterdir() if p.name.endswith(".tmp")] == []


# ---------------------------------------------------------------------------
# Authoritative settlement routing
# ---------------------------------------------------------------------------
@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c2_settlement_delegates_only_to_driver_settle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # contract: V6B2-C2
    repo = _init_repo(tmp_path, "settle_repo")
    coord = repo / ".agents" / "coordination.json"
    coord.parent.mkdir(parents=True)
    coord.write_text(json.dumps({"schema_version": 1, "fencing_token": 7, "active_goals": {}}) + "\n", encoding="utf-8")
    original = coord.read_bytes()
    calls: list[dict] = []

    class _FakeProto:
        def __init__(self, rc: int, payload: dict) -> None:
            self.rc = rc
            self.payload = payload

        def cmd_driver_settle(self, repo_root: Path, **kwargs):
            calls.append({"repo_root": Path(repo_root), **kwargs})
            print(json.dumps(self.payload, indent=2))
            return self.rc

    fake = _FakeProto(
        0,
        {
            "ok": True,
            "task_id": "T102",
            "owner": "forge-loop",
            "epoch": 473,
            "verdict": "DONE",
            "unlocked": True,
            "commit_sha": "abc123",
            "pushed": True,
        },
    )
    monkeypatch.setattr(settlement_engine, "load_proto_module", lambda: fake)

    rc = cli.main(
        [
            "--repo-root",
            str(repo),
            "settle",
            "--task-id",
            "T102",
            "--owner",
            "forge-loop",
            "--expected-epoch",
            "473",
            "--unit-mode",
            "--json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["task_id"] == "T102"
    assert len(calls) == 1
    call = calls[0]
    assert call["repo_root"] == repo.resolve()
    assert call["task_id"] == "T102"
    assert call["owner"] == "forge-loop"
    assert call["expected_epoch"] == 473
    assert call["unit_mode"] is True
    assert call["as_json"] is True
    assert coord.read_bytes() == original

    fake_fail = _FakeProto(
        2,
        {
            "ok": False,
            "error": "STALE_GOAL_REVISION: stale claim",
            "error_code": "STALE_GOAL_REVISION",
            "errors": ["STALE_GOAL_REVISION: stale claim"],
        },
    )
    monkeypatch.setattr(settlement_engine, "load_proto_module", lambda: fake_fail)
    rc_fail = cli.main(["--repo-root", str(repo), "settle", "--json"])
    assert rc_fail == 2
    failed = json.loads(capsys.readouterr().out)
    assert failed["ok"] is False
    assert failed["error_code"] == "STALE_GOAL_REVISION"
    assert failed["error_keys"]
    assert coord.read_bytes() == original

    contract = settlement_engine.settlement_contract()
    assert contract["authoritative_entrypoint"] == "driver-settle"
    assert contract["alternate_mutation_paths"] == []
    assert {"leases", "fencing_epochs", "independent_review", "claimed_goal_revision", "git_cas"}.issubset(
        set(contract["preserves"])
    )

    engine_src = (
        REPO_ROOT / "src" / "agateon_forge" / "engine" / "settlement.py"
    ).read_text(encoding="utf-8")
    cli_src = (
        REPO_ROOT / "src" / "agateon_forge" / "cli" / "commands" / "settlement.py"
    ).read_text(encoding="utf-8")
    assert "subprocess" not in engine_src
    assert "save_coordination" not in engine_src
    assert "write_text" not in engine_src and "write_bytes" not in engine_src
    settle_handler = cli_src.split("def handle_settle", 1)[1]
    assert "atomic_write" not in settle_handler
    assert "write_text" not in settle_handler and "write_bytes" not in settle_handler
    assert "settle_via_driver_settle" in settle_handler


# ---------------------------------------------------------------------------
# Unified JSON envelopes, --schema, error-key hints
# ---------------------------------------------------------------------------
@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c2_forge_cli_schema_and_json_errors_cover_every_command(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # contract: V6B2-C2
    composition.register_default_commands()
    specs = composition.list_commands()
    assert {spec.name for spec in specs} >= {"bootstrap", "settle", "install", "proto"}
    for spec in specs:
        rc_schema = cli.main([spec.name, "--schema", "--json"])
        assert rc_schema == 0
        schema = json.loads(capsys.readouterr().out)
        assert schema["ok"] is True
        assert schema["command"] == spec.name
        assert schema["description"]
        assert isinstance(schema["options"], list)
        flags = {opt.get("flag") for opt in schema["options"]}
        assert "--schema" in flags and "--json" in flags
        assert schema["output_keys"] and "ok" in schema["output_keys"]
        assert {"ok", "error", "error_code", "hint"}.issubset(set(schema["error_keys"]))
        assert schema["examples"]

        rc_err = cli.main([spec.name, "--definitely-invalid", "--json"])
        assert rc_err == 2
        error_payload = json.loads(capsys.readouterr().out)
        assert error_payload["ok"] is False
        assert error_payload["error"]
        assert error_payload["error_code"]
        assert error_payload["hint"]
        assert error_payload["error_keys"]["error"]


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c2_forge_init_runtime_alias_schema_and_error_envelope(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # contract: V6B2-C2
    composition.register_default_commands()
    assert cli.main(["init", "runtime", "--schema", "--json"]) == 0
    schema = json.loads(capsys.readouterr().out)
    assert schema["ok"] is True
    assert schema["command"] == "init-runtime"
    flags = {opt.get("flag") for opt in schema["options"]}
    assert {"--repo-root", "--json", "--schema"}.issubset(flags)
    assert "--mode" not in flags
    assert schema["examples"]
    assert schema["examples"][0]["argv"][:2] == ["init", "runtime"]
    assert {"ok", "error", "error_code", "hint"}.issubset(set(schema["error_keys"]))

    assert cli.main(["init", "runtime", "--definitely-invalid", "--json"]) == 2
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False
    assert err["error_code"] == "ARGUMENT_ERROR"
    assert err["error"]
    assert "--schema" in err["hint"]


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c2_forge_init_runtime_alias_still_runs_runtime_install(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C2
    repo = _init_repo(tmp_path, "init_runtime_alias")
    assert cli.main(["--repo-root", str(repo), "init", "runtime", "--json"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ok"] is True
    assert receipt["runtime_assets_count"] > 0
    assert "missing_host_entrypoints" in receipt and "next_steps" in receipt


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c2_forge_cli_success_and_failure_json_envelopes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # contract: V6B2-C2
    repo = _init_repo(tmp_path, "forge_cli_json")
    assert cli.main(["install", "--repo-root", str(repo), "--json"]) == 0
    install = json.loads(capsys.readouterr().out)
    assert install["ok"] is True and install["install_mode"] == "thin"

    assert cli.main(["doctor", "--repo-root", str(repo), "--json"]) == 0
    doctor = json.loads(capsys.readouterr().out)
    assert doctor["ok"] is True and doctor["install_mode"] == "thin"

    assert cli.main(["protocol", "--topic", "not-a-topic", "--json"]) == 2
    bad_topic = json.loads(capsys.readouterr().out)
    assert bad_topic["ok"] is False
    assert bad_topic["error_code"] == "UNKNOWN_PROTOCOL_TOPIC"
    assert "hint" in bad_topic and "--schema" in bad_topic["hint"]

    assert cli.main(["--repo-root", str(repo), "bootstrap", "--json"]) == 0
    boot = json.loads(capsys.readouterr().out)
    assert boot["ok"] is True and "coordination_sha256" in boot


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c2_proto_cli_schema_and_json_error_envelopes_all_commands() -> None:
    # contract: V6B2-C2
    probe = r'''
import contextlib, io, json, re, sys
from pathlib import Path
sys.path.insert(0, "runtime/scripts")
import proto
from forge_lib import cli_router, cli_schema, guard_ops

cmds = [c for c, _ in cli_router.PRIMARY_COMMANDS]
for routes in cli_router.PRIMARY_GROUP_ROUTES.values():
    cmds.extend(t for t, _ in routes.values())
for _, items in cli_router.INTERNAL_COMMANDS:
    cmds.extend(c for c, _ in items)
cmds = sorted(set(cmds))
bad = []
router_src = Path("runtime/scripts/forge_lib/cli_router.py").read_text(encoding="utf-8")
subcommands = set(re.findall(r"sub\.add_parser\(\s*[\"']([^\"']+)", router_src))
missing_from_registry = sorted(subcommands - set(cmds))
if missing_from_registry:
    bad.append(("registry", 0, "missing-subcommands", missing_from_registry))
for special in ("verify-landed-delivery", "cleanup-goal-branch"):
    if special not in cmds:
        bad.append((special, 0, "special-route-not-registered"))
for cmd in cmds:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = proto.main([cmd, "--schema", "--json"])
    try:
        schema = json.loads(buf.getvalue())
        if rc != 0 or schema.get("ok") is not True:
            bad.append((cmd, rc, "schema-not-ok"))
        elif cmd != "init-goal" and not schema.get("error_keys"):
            bad.append((cmd, rc, "missing-error-keys"))
        elif cmd != "init-goal" and not schema.get("options"):
            bad.append((cmd, rc, "missing-options"))
        elif cmd == "driver-settle" and "STALE_GOAL_REVISION" not in schema.get("error_keys", {}):
            bad.append((cmd, rc, "missing-domain-error-key"))
    except Exception as exc:
        bad.append((cmd, rc, f"schema-json-error: {exc}"))

    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        rc2 = proto.main([cmd, "--definitely-invalid", "--json"])
    try:
        err = json.loads(buf2.getvalue())
        if rc2 != 2 or err.get("ok") is not False or not err.get("error_code") or not err.get("hint"):
            bad.append((cmd, rc2, "error-envelope-invalid", err))
    except Exception as exc:
        bad.append((cmd, rc2, f"error-json-error: {exc}"))

guard_sub = cli_schema._subparsers_action(guard_ops.build_parser())
guard_actions = sorted(guard_sub.choices) if guard_sub is not None else []
if guard_actions != ["check", "init", "verify"]:
    bad.append(("guard", 0, "guard-subparser-enumeration-mismatch", guard_actions))
for action in guard_actions:
    label = f"guard {action}"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = proto.main(["guard", action, "--schema", "--json"])
    try:
        schema = json.loads(buf.getvalue())
        flags = {opt.get("flag") for opt in schema.get("options", [])}
        if rc != 0 or schema.get("ok") is not True or schema.get("command") != label:
            bad.append((label, rc, "guard-schema-not-ok"))
        elif not {"--json", "--schema", "--repo-root"}.issubset(flags):
            bad.append((label, rc, "guard-schema-missing-common-flags", sorted(flags)))
        elif len(flags) <= 3:
            bad.append((label, rc, "guard-schema-missing-action-options", sorted(flags)))
        elif len(schema.get("output_keys", [])) <= 1:
            bad.append((label, rc, "guard-schema-missing-output-keys"))
    except Exception as exc:
        bad.append((label, rc, f"guard-schema-json-error: {exc}"))

    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        rc2 = proto.main(["guard", action, "--definitely-invalid", "--json"])
    try:
        err = json.loads(buf2.getvalue())
        if rc2 != 2 or err.get("ok") is not False or err.get("error_code") != "ARGUMENT_ERROR":
            bad.append((label, rc2, "guard-argument-error-envelope-invalid", err))
        elif err.get("command") != label or "--definitely-invalid" not in str(err.get("error", "")):
            bad.append((label, rc2, "guard-argument-error-missing-context", err))
    except Exception as exc:
        bad.append((label, rc2, f"guard-argument-error-json-error: {exc}"))

print(json.dumps({"command_count": len(cmds), "bad": bad}))
raise SystemExit(1 if bad else 0)
'''
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    summary = json.loads(proc.stdout.strip().splitlines()[-1])
    assert summary["bad"] == []
    assert summary["command_count"] >= 60

    for special in ("verify-landed-delivery", "cleanup-goal-branch"):
        special_proc = subprocess.run(
            [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), special, "--schema", "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert special_proc.returncode == 0, special_proc.stdout + special_proc.stderr
        special_schema = json.loads(special_proc.stdout)
        assert special_schema["ok"] is True
        assert special_schema["command"] == special
        special_flags = {opt["flag"] for opt in special_schema["options"]}
        assert {"--goal", "--json", "--schema", "--repo-root"}.issubset(special_flags)
        if special == "cleanup-goal-branch":
            assert {"--projection-ref", "--allow-legacy-non-projection"}.issubset(special_flags)
        else:
            assert {"--projection-ref", "--candidate-ref", "--base-ref"}.issubset(special_flags)

        special_err = subprocess.run(
            [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), special, "--definitely-invalid", "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert special_err.returncode == 2
        special_err_payload = json.loads(special_err.stdout)
        assert special_err_payload["ok"] is False
        assert special_err_payload["error_code"] == "ARGUMENT_ERROR"
        assert "--schema" in special_err_payload["hint"]

    schema_proc = subprocess.run(
        [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), "configure", "--schema", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    schema = json.loads(schema_proc.stdout)
    assert schema["ok"] is True
    assert schema["command"] == "configure"
    assert schema["examples"]
    assert {"effective_mode", "authorization_ref", "allowed_sources", "warnings"}.issubset(
        set(schema["output_keys"])
    )

    err_proc = subprocess.run(
        [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), "driver-settle", "--bogus", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert err_proc.returncode == 2
    err_payload = json.loads(err_proc.stdout)
    assert err_payload["ok"] is False
    assert err_payload["error_code"] == "ARGUMENT_ERROR"
    assert "--schema" in err_payload["hint"]


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c2_guard_action_schemas_cover_real_options_and_output_keys() -> None:
    # contract: V6B2-C2
    # Regression: guard action schemas must be derived from the real guard
    # parser (action options + output keys), not a hardcoded generic payload,
    # and must work through both proto.py and the forge passthrough CLI.
    expected_flags = {
        "init": {
            "--with-ci",
            "--verify-cmd",
            "--require-review",
            "--force",
            "--json",
            "--schema",
            "--repo-root",
        },
        "verify": {
            "--cmd",
            "--receipt",
            "--session-id",
            "--actor",
            "--timeout",
            "--allow-cmd-override",
            "--override-reason",
            "--json",
            "--schema",
            "--repo-root",
        },
        "check": {
            "--receipt",
            "--review-file",
            "--require-review",
            "--no-require-review",
            "--reviewer-session-id",
            "--json",
            "--schema",
            "--repo-root",
        },
    }
    expected_outputs = {
        "init": {"created_files", "skipped_files", "touched_agents_dir"},
        "verify": {"passed", "receipt_path", "tree_digest", "cmd", "exit_code"},
        "check": {"review_checked", "review_verdict", "reason_codes", "receipt_path"},
    }
    env = dict(os.environ)
    existing_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(SRC_DIR) + (os.pathsep + existing_path if existing_path else "")
    for action in ("init", "verify", "check"):
        invocations = [
            [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), "guard", action, "--schema", "--json"],
            [sys.executable, "-m", "agateon_forge", "guard", action, "--schema", "--json"],
        ]
        for argv in invocations:
            proc = subprocess.run(
                argv,
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            assert proc.returncode == 0, proc.stdout + proc.stderr
            assert proc.stderr == ""
            schema = json.loads(proc.stdout)
            assert schema["ok"] is True
            assert schema["command"] == f"guard {action}"
            assert schema["description"]
            flags = {opt["flag"] for opt in schema["options"]}
            assert expected_flags[action].issubset(flags), sorted(flags)
            outputs = set(schema["output_keys"])
            assert "ok" in outputs and expected_outputs[action].issubset(outputs)
            assert len(outputs) > 1
            assert {"ok", "error", "error_code", "hint", "ARGUMENT_ERROR"}.issubset(
                set(schema["error_keys"])
            )
            assert schema["examples"]

    group_proc = subprocess.run(
        [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), "guard", "--schema", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert group_proc.returncode == 0, group_proc.stdout + group_proc.stderr
    group_schema = json.loads(group_proc.stdout)
    assert group_schema["ok"] is True
    assert group_schema["command"] == "guard"
    assert {entry["action"] for entry in group_schema["actions"]} == {"init", "verify", "check"}
    schema_src = (RUNTIME_SCRIPTS / "forge_lib" / "cli_schema.py").read_text(encoding="utf-8")
    assert not schema_src.endswith("\n\n")


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c2_guard_argument_errors_use_unified_json_envelope() -> None:
    # contract: V6B2-C2
    # Regression: invalid guard arguments must route through the shared JSON
    # argument parser (unified ARGUMENT_ERROR envelope with parse error + invoked
    # action command, no plain argparse usage on stderr), through both entrypoints.
    env = dict(os.environ)
    existing_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(SRC_DIR) + (os.pathsep + existing_path if existing_path else "")
    for action in ("init", "verify", "check"):
        proc = subprocess.run(
            [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), "guard", action, "--definitely-invalid", "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 2
        assert proc.stderr == ""
        payload = json.loads(proc.stdout)
        assert payload["ok"] is False
        assert payload["error_code"] == "ARGUMENT_ERROR"
        assert payload["command"] == f"guard {action}"
        assert "unrecognized arguments: --definitely-invalid" in payload["error"]
        assert payload["errors"] == [payload["error"]]
        assert "--schema" in payload["hint"]
        assert payload["error_keys"]["ARGUMENT_ERROR"]

    forge_proc = subprocess.run(
        [sys.executable, "-m", "agateon_forge", "guard", "check", "--definitely-invalid", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert forge_proc.returncode == 2
    assert forge_proc.stderr == ""
    forge_payload = json.loads(forge_proc.stdout)
    assert forge_payload["ok"] is False
    assert forge_payload["error_code"] == "ARGUMENT_ERROR"
    assert forge_payload["command"] == "guard check"
    assert "unrecognized arguments" in forge_payload["error"]

    bad_value = subprocess.run(
        [
            sys.executable,
            str(RUNTIME_SCRIPTS / "proto.py"),
            "guard",
            "verify",
            "--timeout",
            "not-an-int",
            "--json",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_value.returncode == 2
    assert bad_value.stderr == ""
    bad_payload = json.loads(bad_value.stdout)
    assert bad_payload["ok"] is False
    assert bad_payload["error_code"] == "ARGUMENT_ERROR"
    assert bad_payload["command"] == "guard verify"
    assert "invalid int value" in bad_payload["error"]


@pytest.mark.integration
@pytest.mark.contract
def test_v6b2_c2_proto_json_emits_unified_envelope_for_command_exceptions(
    tmp_path: Path,
) -> None:
    # contract: V6B2-C2
    # Regression: direct `proto.py --json` must catch operational exceptions
    # (for example PermissionError/FileExistsError from state persistence) and
    # emit the unified JSON error envelope instead of an empty stdout traceback.
    repo = tmp_path / "blocked_repo"
    repo.mkdir()
    (repo / ".agents").write_text("not a directory\n", encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            str(RUNTIME_SCRIPTS / "proto.py"),
            "--repo-root",
            str(repo),
            "configure",
            "--mode",
            "single_goal",
            "--json",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert payload["command"] == "configure"
    assert payload["error_code"] == "COMMAND_ERROR"
    assert payload["error"]
    assert payload["errors"] == [payload["error"]]
    assert "FileExistsError" in payload["error"]
    assert "--schema" in payload["hint"]
    assert {"ok", "error", "error_code", "errors", "hint"}.issubset(
        set(payload["error_keys"])
    )


# ---------------------------------------------------------------------------
# SKILL migration + zero SQLite / zero third-party runtime deps
# ---------------------------------------------------------------------------
@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c2_skill_static_examples_migrated_to_schema() -> None:
    # contract: V6B2-C2
    skill_path = REPO_ROOT / "runtime" / "skills" / "autodev-protocol" / "SKILL.md"
    raw = skill_path.read_bytes()
    text = raw.decode("utf-8")
    assert len(raw) <= 12089
    assert "--schema --json" in text
    assert "proto.py configure --schema --json" in text
    assert "proto.py probe-capabilities --schema --json" in text
    assert "forge install --schema --json" in text
    assert "1. **Installed identity**" not in text
    assert "2. **Policy & authorization**" not in text
    assert "Verifiable Setup Receipt" in text

    schema_proc = subprocess.run(
        [sys.executable, str(RUNTIME_SCRIPTS / "proto.py"), "probe-capabilities", "--schema", "--json"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    schema = json.loads(schema_proc.stdout)
    assert schema["ok"] is True and schema["examples"]
    assert {"highest_supported_tier", "zero_idle_model_cost", "missing_capabilities", "degradation_reason"}.issubset(
        set(schema["output_keys"])
    )


@pytest.mark.fast
@pytest.mark.contract
def test_v6b2_c2_no_sqlite_and_zero_runtime_dependencies() -> None:
    # contract: V6B2-C2
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["dependencies"] == []
    scan_roots = [REPO_ROOT / "src" / "agateon_forge", RUNTIME_SCRIPTS]
    for root in scan_roots:
        for path in root.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            assert "sqlite3" not in text and "sqlite" not in text.lower()
