"""Unit and contract tests for Forge v0.4.0 T405 (F4-C4):
- Failure taxonomy (`transient`, `environment`, `conflict`, `logic`, `permission`) and bounded retry/escalation.
- Same-workspace vs. cross-node CAS/fencing recovery (`git_fencing_protects_external_api=False`).
- Intent-first writeback recording, multi-page remote comment deduplication scan, and hard stop
  (zero POSTs) when remote pre-check GET fails or returns unknown state.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTO_PATH = REPO_ROOT / "runtime/scripts/proto.py"
INSTALL_SH = REPO_ROOT / "templates/install.sh"


def _load_proto():
    spec = importlib.util.spec_from_file_location("forge_proto_t405", PROTO_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


proto = _load_proto()


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra:
        env.update(extra)
    return env


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=check,
    )


def _init_host(tmp_path: Path, name: str = "host") -> Path:
    host = tmp_path / name
    host.mkdir(parents=True, exist_ok=True)
    _git(host, "init", "-b", "main")
    _git(host, "config", "user.name", "Forge Test")
    _git(host, "config", "user.email", "forge@example.com")
    (host / "README.md").write_text("# Host\n", encoding="utf-8")
    _git(host, "add", "README.md")
    _git(host, "commit", "-m", "chore: init host")
    _git(host, "checkout", "-b", "dev/auto-dev")

    (host / ".agents/current").mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["sh", str(INSTALL_SH), str(host), "--source-dir", str(REPO_ROOT)],
        capture_output=True,
        text=True,
        env=_clean_env(),
    )
    assert res.returncode == 0, res.stderr + res.stdout
    return host


def _host_proto(host: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, ".agents/scripts/proto.py", *args],
        cwd=host,
        env=_clean_env(),
        capture_output=True,
        text=True,
        check=check,
    )


# contract: F4-C4
def test_failure_taxonomy_classification_all_five_classes(tmp_path: Path) -> None:
    """classify-failure distinguishes transient, environment, conflict, logic, and permission with bounded retry/escalation."""
    host = _init_host(tmp_path, "host-classify-fail")

    cases = [
        ("HTTP Error 503: Service Temporarily Unavailable", 1, "transient", True, 3, "BOUNDED_RETRY"),
        ("gh CLI not available in PATH", 127, "environment", False, 0, "BLOCK_OR_DOWNGRADE"),
        ("STALE_DISPATCH: non-fast-forward CAS mismatch", 3, "conflict", False, 0, "DISCARD_AND_REDISPATCH"),
        ("NO_PROGRESS_EXIT_ZERO: pytest AssertionError", 4, "logic", True, 2, "BOUNDED_REWORK"),
        ("HTTP 403 Forbidden: authorization_revoked", 1, "permission", False, 0, "STOP_AND_ESCALATE"),
    ]
    for msg, rc, exp_cls, exp_retry, exp_max, exp_act in cases:
        res = _host_proto(
            host,
            "classify-failure",
            "--message",
            msg,
            "--exit-code",
            str(rc),
            "--json",
            check=True,
        )
        data = json.loads(res.stdout)
        assert data["failure_class"] == exp_cls
        assert data["retryable"] is exp_retry
        assert data["max_retries"] == exp_max
        assert data["recommended_action"] == exp_act


# contract: F4-C4
def test_same_workspace_vs_cross_node_recovery_and_api_boundary(tmp_path: Path) -> None:
    """recover-preclaim distinguishes same_workspace vs cross_node and explicitly states Git fencing does not protect external APIs."""
    host = _init_host(tmp_path, "host-recovery")
    _git(host, "add", "-A")
    _git(host, "commit", "-m", "chore: commit forge install")

    # 1. Cross-node recovery mode: does not mutate workspace, requires isolated workspace & remote CAS
    cross_res = _host_proto(host, "recover-preclaim", "--mode", "cross_node", "--json", check=True)
    cross_json = json.loads(cross_res.stdout)
    assert cross_json["status"] == "cross_node_cas_required"
    assert cross_json["recovery_model"]["recovery_scope"] == "cross_node"
    assert cross_json["recovery_model"]["requires_isolated_workspace"] is True
    assert cross_json["recovery_model"]["requires_pid_liveness_proof"] is False
    assert cross_json["recovery_model"]["git_fencing_protects_external_api"] is False

    # 2. Same-workspace recovery: dirty lock + dirty product file -> REFUSED (never discards product edits)
    lock_path = host / ".agents/lock.json"
    lock_path.write_text(json.dumps({"schema_version": 2, "status": "locked", "owner": "dead", "task_id": "T1", "fencing_token": 9}), encoding="utf-8")
    (host / "README.md").write_text("# Uncommitted product edit\n", encoding="utf-8")
    ref_res = _host_proto(host, "recover-preclaim", "--mode", "same_workspace", "--json")
    assert ref_res.returncode == 1
    ref_json = json.loads(ref_res.stdout)
    assert ref_json["status"] == "refused"
    assert ref_json["recovery_model"]["recovery_scope"] == "same_workspace"
    assert ref_json["recovery_model"]["git_fencing_protects_external_api"] is False

    # 3. Same-workspace recovery: dirty lock ONLY -> RECOVERED cleanly from HEAD
    _git(host, "checkout", "--", "README.md")
    ok_res = _host_proto(host, "recover-preclaim", "--mode", "same_workspace", "--json", check=True)
    ok_json = json.loads(ok_res.stdout)
    assert ok_json["status"] == "recovered"
    assert ok_json["recovered"] is True


def _init_host_with_bare_remote(tmp_path: Path, name: str) -> tuple[Path, Path]:
    bare = tmp_path / f"{name}-origin.git"
    bare.mkdir()
    _git(bare, "init", "--bare")
    host = _init_host(tmp_path, name)
    _git(host, "remote", "add", "origin", str(bare))
    _git(host, "push", "-u", "origin", "dev/auto-dev")
    return host, bare


def _github_writeback_fixture(tmp_path: Path, name: str) -> tuple[Path, Path]:
    host, bare = _init_host_with_bare_remote(tmp_path, name)
    (host / ".agents/config.json").write_text(
        json.dumps({
            "integration_branch": "dev/auto-dev",
            "project_policy": {
                "mode": "bounded_continuous",
                "authorization_ref": "auth-wb",
                "trusted_publishers": ["forge-publisher"],
                "input_sources": {"writeback_sink": "github", "github_repo": "org/repo"},
            },
        }),
        encoding="utf-8",
    )
    lock_path = host / ".agents/lock.json"
    lock = json.loads(lock_path.read_text())
    lock.update(status="completed", fencing_token=6)
    lock_path.write_text(json.dumps(lock), encoding="utf-8")
    with redirect_stdout(io.StringIO()):
        assert proto.cmd_record_writeback(
            host, wb_id="wb-gh-200", source_id="issue:org/repo#200",
            source_ref="https://github.com/org/repo/issues/200", goal_id="G1",
            candidate=_git(host, "rev-parse", "HEAD").stdout.strip(),
            delivery_state="released", status="pending",
        ) == 0
    _git(host, "add", ".agents")
    _git(host, "commit", "-m", "configure github and record pending delivery")
    _git(host, "push", "origin", "dev/auto-dev")
    return host, bare


def _run_github_writeback(host: Path, **overrides: Any) -> tuple[int, dict[str, Any]]:
    arguments = dict(wb_id="wb-gh-200", body="Goal G1 released", sink="github", as_json=True)
    arguments.update(overrides)
    buf = io.StringIO()
    with redirect_stdout(buf):
        result = proto.cmd_execute_writeback(host, **arguments)
    return result, json.loads(buf.getvalue())


def _remote_writeback(bare: Path) -> dict[str, Any]:
    state = _git(bare, "show", "dev/auto-dev:.agents/project-state.json").stdout
    return json.loads(state)["pending_writebacks"][0]


# contract: F4-C4
def test_writeback_intent_first_paginated_dedup_and_hard_stop_on_precheck_error(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    host, bare = _github_writeback_fixture(tmp_path, "host-wb-safety")
    publisher = {"login": "forge-publisher", "id": 71}
    posts = []

    def auth(_root: Path, *args: str) -> dict[str, Any]:
        if args == ("user",):
            return publisher
        posts.append(args)
        raise AssertionError("The test must not POST")

    monkeypatch.setattr(proto, "_github_authenticated_json", auth)
    monkeypatch.setattr(proto, "_github_api_get_page", lambda *_: (None, None, ["503 Unavailable"]))
    rc, failed = _run_github_writeback(host)
    assert rc == 1 and failed["precheck_state"] == "UNKNOWN"
    assert failed["intent_pushed_remote"] is True
    intent = _remote_writeback(bare)
    assert intent["writeback_id"] == "wb-gh-200" and intent["intent_recorded_at"]
    assert "post_attempt_id" not in intent

    monkeypatch.setattr(proto, "_github_api_get_page", lambda *_: ({"message": "not an array"}, None, []))
    assert _run_github_writeback(host)[1]["precheck_state"] == "UNKNOWN"
    monkeypatch.setattr(proto, "_github_api_get_page", lambda _root, endpoint: ([], endpoint, []))
    assert _run_github_writeback(host)[1]["precheck_state"] == "UNKNOWN"
    assert "post_attempt_id" not in _remote_writeback(bare)

    monkeypatch.setattr(proto, "_github_api_get_page", lambda *_: ([{"message": "bad item"}], None, []))
    assert _run_github_writeback(host)[1]["precheck_state"] == "UNKNOWN"

    def paginated(_root: Path, endpoint: str) -> tuple[list[dict[str, Any]], str | None, list[str]]:
        good = {"id": 902, "body": intent["writeback_marked_body"], "user": publisher,
                "issue_url": "https://api.github.com/repos/org/repo/issues/200"}
        if "page=2" in endpoint:
            return [good], None, []
        return [
            dict(good, id=901, user={"login": "attacker", "id": 72}),
            dict(good, id=903, body="Changed " + good["body"]),
        ], "repos/org/repo/issues/200/comments?per_page=100&page=2", []

    monkeypatch.setattr(proto, "_github_api_get_page", paginated)
    rc, result = _run_github_writeback(host)
    assert rc == 0 and result["reconciled_from_remote"]
    assert result["scanned_pages"] == 2 and result["remote_comment_id"] == 902
    assert _remote_writeback(bare)["remote_comment_id"] == 902
    assert posts == []


# contract: F4-C4
def test_writeback_github_preserves_post_reservation_and_reconciles_lost_response(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    host, bare = _github_writeback_fixture(tmp_path, "host-wb-remote-ok")
    publisher = {"login": "forge-publisher", "id": 71}
    posts = []

    def auth(_root: Path, *args: str) -> dict[str, Any]:
        if args == ("user",):
            return publisher
        intent = _remote_writeback(bare)
        assert intent["status"] == "pending" and intent["post_attempt_id"]
        assert args[:3] == ("--method", "POST", "repos/org/repo/issues/200/comments")
        posts.append({
            "id": 902, "body": args[-1].removeprefix("body="), "user": publisher,
            "issue_url": "https://api.github.com/repos/org/repo/issues/200",
        })
        raise OSError("transport lost after POST")

    monkeypatch.setattr(proto, "_github_authenticated_json", auth)
    monkeypatch.setattr(proto, "_github_api_get_page", lambda *_: ([], None, []))
    assert _run_github_writeback(host)[0] == 1
    assert len(posts) == 1
    assert _run_github_writeback(host)[1]["precheck_state"] == "UNKNOWN"
    assert _run_github_writeback(host, body="different content")[0] == 1
    assert _run_github_writeback(host, source_id="issue:org/repo#201")[0] == 1
    assert len(posts) == 1

    monkeypatch.setattr(proto, "_github_api_get_page", lambda *_: (posts[:], None, []))
    rc, receipt = _run_github_writeback(host)
    assert rc == 0 and receipt["reconciled_from_remote"]
    assert _remote_writeback(bare)["status"] == "completed" and len(posts) == 1


# contract: F4-C4
def test_writeback_refuses_to_post_with_another_executors_reservation(tmp_path: Path, monkeypatch: Any) -> None:
    host, bare = _github_writeback_fixture(tmp_path, "host-wb-overwritten-reservation")
    calls = []
    original = proto.auto_exec.persist_writeback_intent_to_git

    def auth(_root: Path, *args: str) -> dict[str, Any]:
        calls.append(args)
        return {"login": "forge-publisher", "id": 71}

    def replace_reservation(root: Path, **kwargs: Any) -> dict[str, Any]:
        state = proto.load_project_state(root)
        intent = state["pending_writebacks"][0]
        if intent.get("post_attempt_id"):
            intent["post_attempt_id"] = "competing-executor-reservation"
            proto.save_project_state(root, state)
        return original(root, **kwargs)

    monkeypatch.setattr(proto, "_github_authenticated_json", auth)
    monkeypatch.setattr(proto, "_github_api_get_page", lambda *_: ([], None, []))
    monkeypatch.setattr(proto.auto_exec, "persist_writeback_intent_to_git", replace_reservation)
    rc, result = _run_github_writeback(host)
    assert rc == 1 and result["aborted_before_side_effect"]
    assert _remote_writeback(bare)["post_attempt_id"] == "competing-executor-reservation"
    assert calls == [("user",)]


# contract: F4-C4
def test_harness_context_requires_absence_of_github_api_credentials(tmp_path: Path, monkeypatch: Any) -> None:
    host, _bare = _github_writeback_fixture(tmp_path, "host-wb-harness-context")
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-only-sentinel")
    assert proto.cmd_check_harness_context(host) == 1
    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.setattr(proto.shutil, "which", lambda name: "/fixture/gh" if name == "gh" else None)
    monkeypatch.setattr(proto.subprocess, "run", lambda *_, **__: subprocess.CompletedProcess([], 0, "", "cached login"))
    assert proto.cmd_check_harness_context(host) == 1
    monkeypatch.setattr(
        proto.subprocess, "run",
        lambda *_, **__: subprocess.CompletedProcess([], 1, "", "You are not logged into any GitHub hosts."),
    )
    assert proto.cmd_check_harness_context(host) == 0


# contract: F4-C4
def test_writeback_github_rechecks_authority_after_scan_and_rejects_stale_worker(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    host, bare = _github_writeback_fixture(tmp_path, "host-wb-cas-reject")
    other = tmp_path / "other-node"
    _git(tmp_path, "clone", "--branch", "dev/auto-dev", str(bare), str(other))
    _git(other, "config", "user.email", "other@example.com")
    _git(other, "config", "user.name", "Other Node")
    calls = []

    def auth(_root: Path, *args: str) -> dict[str, Any]:
        calls.append(args)
        assert args == ("user",)
        return {"login": "forge-publisher", "id": 71}

    def revoke_after_scan(*_: Any) -> tuple[list[Any], None, list[str]]:
        _git(other, "pull", "--ff-only")
        cfg = other / ".agents/config.json"
        policy = json.loads(cfg.read_text())
        policy["project_policy"]["authorization_revoked"] = True
        cfg.write_text(json.dumps(policy), encoding="utf-8")
        _git(other, "add", ".agents/config.json")
        _git(other, "commit", "-m", "revoke authorization during comment scan")
        _git(other, "push", "origin", "dev/auto-dev")
        return [], None, []

    monkeypatch.setattr(proto, "_github_authenticated_json", auth)
    monkeypatch.setattr(proto, "_github_api_get_page", revoke_after_scan)
    rc, result = _run_github_writeback(host)
    assert rc == 1 and result["aborted_before_side_effect"]
    assert "AUTHORITY_CONFLICT" in result["last_error"]
    assert "post_attempt_id" not in _remote_writeback(bare)
    assert _run_github_writeback(host)[0] == 1
    _git(host, "pull", "--ff-only")
    assert "STOP_REVOKED" in _run_github_writeback(host)[1]["error"]
    assert calls == [("user",)]


# contract: F4-C4
def test_recover_preclaim_cross_node_fetches_remote_state_lease_and_side_effect_guard(
    tmp_path: Path,
) -> None:
    """recover-preclaim --workspace-mode cross_node fetches remote lock/state, evaluates lease expiry, and blocks blind re-POSTs."""
    node_a, bare = _init_host_with_bare_remote(tmp_path, "node-a-cross")
    node_b = tmp_path / "node-b-cross"
    _git(tmp_path, "clone", "--branch", "dev/auto-dev", str(bare), str(node_b))
    _git(node_b, "config", "user.email", "nodeb@example.com")
    _git(node_b, "config", "user.name", "Node B")

    # Case 1: Node A acquires unexpired remote lease + persists pending writeback intent on origin
    (node_a / ".agents/lock.json").write_text(
        json.dumps(
            {
                "status": "locked",
                "owner": "worker-node-a",
                "task_id": "T408",
                "fencing_token": 9,
                "expire_at": "2099-01-01T00:00:00Z",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (node_a / ".agents/project-state.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "pending_writebacks": [
                    {
                        "id": "wb-unconfirmed-1",
                        "writeback_id": "wb-unconfirmed-1",
                        "source_id": "issue:org/repo#401",
                        "source_ref": "https://github.com/org/repo/issues/401",
                        "status": "pending",
                        "intent_recorded_at": "2026-12-10T07:00:00Z",
                        "updated_at": "2026-12-10T07:00:00Z",
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(node_a, "add", ".agents/lock.json", ".agents/project-state.json")
    _git(node_a, "commit", "-m", "chore: node A active lease and pending writeback")
    _git(node_a, "push", "origin", "dev/auto-dev")

    # Node B (still at stale local HEAD) invokes CLI recover-preclaim --workspace-mode cross_node --json
    buf1 = io.StringIO()
    with redirect_stdout(buf1):
        rc1 = proto.main(
            ["--repo-root", str(node_b), "recover-preclaim", "--workspace-mode", "cross_node", "--json"]
        )
    assert rc1 == 0
    out1 = json.loads(buf1.getvalue())
    assert out1["status"] == "cross_node_cas_required"
    assert out1["remote_fetched"] is True
    assert out1["remote_lock_status"] == "locked"
    assert out1["remote_fencing_token"] == 9
    assert out1["remote_owner"] == "worker-node-a"
    assert out1["remote_task"] == "T408"
    assert out1["lease_expired"] is False
    assert out1["can_attempt_cas_takeover"] is False
    assert out1["side_effect_guard_blocked"] is True
    assert out1["block_blind_repost"] is True
    assert len(out1["unconfirmed_writebacks"]) == 1
    assert out1["unconfirmed_writebacks"][0]["id"] == "wb-unconfirmed-1"
    assert out1["recovery_model"]["side_effect_guard_blocked"] is True
    assert out1["recovery_model"]["block_blind_repost"] is True
    assert out1["recovery_model"]["remote_fencing_token"] == 9

    # Case 2: Remote lease expires + writeback precheck_state is UNKNOWN
    (node_a / ".agents/lock.json").write_text(
        json.dumps(
            {
                "status": "locked",
                "owner": "worker-node-a",
                "task_id": "T408",
                "fencing_token": 10,
                "expire_at": "2020-01-01T00:00:00Z",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (node_a / ".agents/project-state.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "pending_writebacks": [
                    {
                        "id": "wb-unknown-2",
                        "writeback_id": "wb-unknown-2",
                        "source_id": "issue:org/repo#402",
                        "status": "failed",
                        "precheck_state": "UNKNOWN",
                        "intent_recorded_at": "2026-12-10T07:05:00Z",
                        "updated_at": "2026-12-10T07:05:00Z",
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    _git(node_a, "add", ".agents/lock.json", ".agents/project-state.json")
    _git(node_a, "commit", "-m", "chore: expired lease and unknown writeback")
    _git(node_a, "push", "origin", "dev/auto-dev")

    buf2 = io.StringIO()
    with redirect_stdout(buf2):
        rc2 = proto.cmd_recover_preclaim(node_b, workspace_mode="cross_node", as_json=True)
    assert rc2 == 0
    out2 = json.loads(buf2.getvalue())
    assert out2["remote_fencing_token"] == 10
    assert out2["lease_expired"] is True
    assert out2["can_attempt_cas_takeover"] is True
    assert out2["side_effect_guard_blocked"] is True
    assert out2["block_blind_repost"] is True
    assert out2["unconfirmed_writebacks"][0]["id"] == "wb-unknown-2"

    # Case 3: Broken origin remote -> git fetch fails -> non-zero exit & remote_fetch_failed
    _git(node_b, "remote", "set-url", "origin", str(tmp_path / "does-not-exist.git"))
    buf3 = io.StringIO()
    with redirect_stdout(buf3):
        rc3 = proto.cmd_recover_preclaim(node_b, workspace_mode="cross_node", as_json=True)
    assert rc3 == 1
    out3 = json.loads(buf3.getvalue())
    assert out3["status"] == "remote_fetch_failed"
    assert out3["remote_fetched"] is False
